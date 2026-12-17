from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
import asyncio
import json
import shutil
import time
import logging
import tempfile
import os
import uuid
from pathlib import Path
from zipfile import BadZipFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from app.core.security import SlidingWindowRateLimiter, client_ip, csv_env
from app.services.conciliador import procesar_conciliacion
from app.services.job_manager import JobCapacityExceeded, job_manager
from app.services.comparacion_nomina import comparar_nomina
from app.services.resultados_nomina import resultados_nomina


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def validar_carga_excel(archivo: UploadFile, contenido: bytes, etiqueta: str):
    nombre = archivo.filename or "archivo sin nombre"

    if not nombre.lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=400,
            detail=(
                f"{etiqueta} ('{nombre}') debe ser un archivo .xlsx. "
                "Los archivos .xls no son compatibles."
            ),
        )

    if not contenido.startswith(b"PK\x03\x04"):
        raise HTTPException(
            status_code=400,
            detail=(
                f"{etiqueta} ('{nombre}') no es un archivo Excel válido "
                "o está dañado."
            ),
        )


async def guardar_upload(archivo: UploadFile, destino: str, etiqueta: str):
    nombre = archivo.filename or "archivo sin nombre"
    if not nombre.lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=400,
            detail=f"{etiqueta} ('{nombre}') debe ser un archivo .xlsx.",
        )

    total = 0
    firma = b""
    with open(destino, "wb") as salida:
        while bloque := await archivo.read(1024 * 1024):
            if not firma:
                firma = bloque[:4]
            total += len(bloque)
            if total > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"{etiqueta} supera el límite de 50 MB.",
                )
            salida.write(bloque)

    if firma != b"PK\x03\x04":
        raise HTTPException(
            status_code=400,
            detail=f"{etiqueta} ('{nombre}') no es un archivo Excel válido o está dañado.",
        )


app = FastAPI(
    docs_url=None if os.getenv("ENABLE_API_DOCS", "false").lower() != "true" else "/docs",
    redoc_url=None,
)


@app.get("/nomina", include_in_schema=False)
def interfaz_nomina():
    return FileResponse(Path(__file__).parent / "app" / "static" / "nomina.html", media_type="text/html")

allowed_origins = csv_env(
    "ALLOWED_ORIGINS",
    "https://web.conciliacion.ricardopajarocoatl.com,http://localhost:4200",
)
allowed_hosts = csv_env(
    "ALLOWED_HOSTS",
    "api.conciliacion.ricardopajarocoatl.com,localhost,127.0.0.1,testserver",
)

app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Accept", "Content-Type"],
)

rate_limiter = SlidingWindowRateLimiter(
    requests=int(os.getenv("RATE_LIMIT_REQUESTS", "10")),
    window_seconds=int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "900")),
)


@app.middleware("http")
async def limitar_creacion_de_conciliaciones(request, call_next):
    if request.method == "POST" and request.url.path in ("/conciliar", "/conciliaciones", "/comparacion-nomina"):
        allowed, retry_after = rate_limiter.check(client_ip(request))
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Demasiadas conciliaciones. Intenta de nuevo más tarde."},
                headers={"Retry-After": str(retry_after)},
            )
    return await call_next(request)


@app.post("/comparacion-nomina", summary="Comparar un PDF de nómina con un Excel")
async def comparar_nomina_endpoint(
    pdf: UploadFile = File(...),
    excel: UploadFile = File(...),
    hoja_nombre: str | None = Form(None),
    hoja_numero: int | None = Form(None),
    columnas: str | None = Form(None),
    columnas_excel: str | None = Form(None),
    columnas_pdf: str | None = Form(None),
):
    tmp = tempfile.mkdtemp(prefix="nomina-")
    try:
        if hoja_nombre is not None and hoja_numero is not None:
            raise HTTPException(422, "Indica el nombre o el número de hoja, no ambos.")
        if columnas and columnas_excel:
            raise HTTPException(422, 'Envía columnas_excel o columnas, no ambos.')
        def leer_mapa(valor, nombre):
            if valor is None:
                return None
            try:
                resultado = json.loads(valor)
            except (ValueError, TypeError) as error:
                raise HTTPException(422, f"{nombre} debe ser un objeto JSON válido.") from error
            if not isinstance(resultado, dict):
                raise HTTPException(422, f"{nombre} debe ser un objeto JSON.")
            return resultado
        mapa = leer_mapa(columnas_excel if columnas_excel is not None else columnas, 'columnas_excel')
        mapa_pdf = leer_mapa(columnas_pdf, 'columnas_pdf')
        if not (pdf.filename or '').lower().endswith('.pdf'):
            raise HTTPException(400, "El archivo de nómina debe ser un PDF.")
        pdf_path, excel_path = os.path.join(tmp, 'nomina.pdf'), os.path.join(tmp, 'entrada.xlsx')
        salida = os.path.join(tmp, 'comparacion_nomina.xlsx')
        salida_pdf = os.path.join(tmp, 'nomina_extraida_pdf.xlsx')
        await guardar_upload(excel, excel_path, 'Archivo Excel')
        total = 0
        firma = b''
        with open(pdf_path, 'wb') as archivo:
            while bloque := await pdf.read(1024 * 1024):
                if total == 0:
                    firma = bloque[:5]
                total += len(bloque)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, 'El PDF supera el límite de 50 MB.')
                archivo.write(bloque)
        if firma != b'%PDF-':
            raise HTTPException(400, 'El archivo PDF no es válido.')
        await run_in_threadpool(comparar_nomina, pdf_path, excel_path, salida,
                                hoja_nombre if hoja_nombre is not None else hoja_numero, mapa, salida_pdf, mapa_pdf)
        os.remove(pdf_path)
        os.remove(excel_path)
        identificador, expira = resultados_nomina.registrar(tmp)
        return JSONResponse({
            'id': identificador,
            'expira_en': expira,
            'archivos': {
                'comparacion': {'nombre': 'comparacion_nomina.xlsx', 'url': f'/comparacion-nomina/{identificador}/archivos/comparacion'},
                'pdf_convertido': {'nombre': 'nomina_extraida_pdf.xlsx', 'url': f'/comparacion-nomina/{identificador}/archivos/pdf'},
            },
        }, headers={'Cache-Control': 'no-store'})
    except HTTPException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    except (ValueError, KeyError, BadZipFile) as error:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(422, str(error).strip("'")) from error
    except Exception as error:
        shutil.rmtree(tmp, ignore_errors=True)
        referencia = uuid.uuid4().hex[:8]
        logger.exception('Error en comparación de nómina. referencia=%s', referencia)
        raise HTTPException(500, f'No se pudo procesar la nómina. Referencia: {referencia}.') from error


@app.get('/comparacion-nomina/{identificador}/archivos/{tipo}')
def descargar_resultado_nomina(identificador: str, tipo: str):
    ruta = resultados_nomina.obtener(identificador, tipo)
    if ruta is None:
        raise HTTPException(404, 'Archivo no encontrado o resultado vencido.')
    return FileResponse(ruta, filename=os.path.basename(ruta),
                        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Cache-Control': 'no-store'})


@app.post("/conciliar")
async def conciliar(
    banco: UploadFile = File(...),
    ventas: UploadFile = File(...),
    omitir_primera_fila: bool = Form(True)
):
    try:
        logger.info(
            "Solicitud recibida. banco=%s ventas=%s omitir_primera_fila=%s",
            banco.filename,
            ventas.filename,
            omitir_primera_fila
        )

        tmp = tempfile.mkdtemp()

        logger.info("Directorio temporal creado: %s", tmp)

        banco_path = os.path.join(tmp, "banco.xlsx")
        ventas_path = os.path.join(tmp, "ventas.xlsx")
        salida_path = os.path.join(tmp, "resultado.xlsx")

        logger.info("Guardando archivos recibidos")

        await guardar_upload(banco, banco_path, "Archivo Banco")
        await guardar_upload(ventas, ventas_path, "Archivo Ventas")

        logger.info(
            "Archivos guardados. banco=%s ventas=%s",
            banco_path,
            ventas_path
        )

        logger.info("Iniciando conciliación")

        procesar_conciliacion(
            banco=banco_path,
            ventas=ventas_path,
            salida=salida_path,
            omitir_primera_fila=omitir_primera_fila
        )

        logger.info("Conciliación finalizada")

        existe_archivo = os.path.exists(salida_path)

        logger.info(
            "Resultado generado. ruta=%s existe=%s",
            salida_path,
            existe_archivo
        )

        if not existe_archivo:
            logger.error(
                "No se encontró el archivo de salida: %s",
                salida_path
            )
            raise RuntimeError(
                f"No se generó el archivo {salida_path}"
            )

        logger.info(
            "Enviando archivo resultado.xlsx al cliente"
        )

        return FileResponse(
            salida_path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="resultado.xlsx",
            background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True),
        )
    except HTTPException:
        if "tmp" in locals():
            shutil.rmtree(tmp, ignore_errors=True)
        raise
    except (ValueError, KeyError, BadZipFile) as error:
        if "tmp" in locals():
            shutil.rmtree(tmp, ignore_errors=True)
        logger.warning(
            "Datos de conciliación inválidos. banco=%s ventas=%s error=%s",
            banco.filename,
            ventas.filename,
            error,
        )
        raise HTTPException(
            status_code=422,
            detail=str(error).strip("'"),
        ) from error
    except Exception as error:
        if "tmp" in locals():
            shutil.rmtree(tmp, ignore_errors=True)
        referencia = uuid.uuid4().hex[:8]
        logger.exception(
            "Error procesando conciliación. referencia=%s banco=%s ventas=%s",
            referencia,
            banco.filename,
            ventas.filename
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Ocurrió un error inesperado al procesar la conciliación. "
                f"Referencia: {referencia}."
            ),
        ) from error


@app.post("/conciliaciones", status_code=202)
async def crear_conciliacion(
    banco: UploadFile = File(...),
    ventas: UploadFile = File(...),
    omitir_primera_fila: bool = Form(True),
):
    tmp = tempfile.mkdtemp(prefix="conciliacion-")
    banco_path = os.path.join(tmp, "banco.xlsx")
    ventas_path = os.path.join(tmp, "ventas.xlsx")
    try:
        await guardar_upload(banco, banco_path, "Archivo Banco")
        await guardar_upload(ventas, ventas_path, "Archivo Ventas")
        try:
            return job_manager.create(
                directory=tmp,
                banco_path=banco_path,
                ventas_path=ventas_path,
                omitir_primera_fila=omitir_primera_fila,
            )
        except JobCapacityExceeded as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


@app.get("/conciliaciones/{job_id}")
def obtener_conciliacion(job_id: str):
    job = job_manager.snapshot(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Conciliación no encontrada.")
    return job


@app.get("/conciliaciones/{job_id}/eventos")
async def eventos_conciliacion(job_id: str):
    if not job_manager.get(job_id):
        raise HTTPException(status_code=404, detail="Conciliación no encontrada.")

    async def generar_eventos():
        ultima_secuencia = -1
        ultimo_heartbeat = time.monotonic()
        while True:
            estado = job_manager.snapshot(job_id)
            if not estado:
                return
            if estado["sequence"] != ultima_secuencia:
                ultima_secuencia = estado["sequence"]
                yield (
                    f"id: {ultima_secuencia}\n"
                    "event: progreso\n"
                    f"data: {json.dumps(estado, ensure_ascii=False)}\n\n"
                )
                ultimo_heartbeat = time.monotonic()
            elif time.monotonic() - ultimo_heartbeat >= 15:
                yield ": keep-alive\n\n"
                ultimo_heartbeat = time.monotonic()
            if estado["status"] in ("completed", "failed"):
                return
            await asyncio.sleep(0.25)

    return StreamingResponse(
        generar_eventos(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/conciliaciones/{job_id}/resultado")
def descargar_resultado(job_id: str):
    job = job_manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Conciliación no encontrada.")
    if job.status == "failed":
        raise HTTPException(status_code=422, detail=job.error)
    if job.status != "completed" or not os.path.exists(job.output_path):
        raise HTTPException(status_code=409, detail="La conciliación todavía no está lista.")
    return FileResponse(
        job.output_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="resultado.xlsx",
    )
@app.get("/health")
def health():
    logger.info("Health check")
    return {"status": "ok"}
