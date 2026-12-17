"""Extracción y comparación del reporte de nómina con una hoja Excel."""
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from pypdf import PdfReader


CAMPOS_PDF = [
    "Clave", "Nombre del trabajador", "Días trabajados", "Sueldo", "Otras percep.",
    "Total percep.", "Neto pagado", "Total en especie", "Salario por Hora", "Total IMSS",
    "Horas por día", "Total ISR", "Subs. Empleo", "Otras deduc.", "Total deduc.",
    "T. Efectivo", "N.S.S.", "RFC", "CURP", "Sal.Diario", "S.D.I.", "D. Jornada",
    "F. Alta", "Tipo salario", "U.T. Laboradas",
]
DEFAULT_COLUMNAS = {
    "clave": "Clave", "nombre": "Nombre completo",
    "percepciones": "Total de percepciones", "deducciones": "Total de deducciones",
    "neto": "Neto final a pagar",
}
DEFAULT_COLUMNAS_PDF = {
    "clave": "Clave", "nombre": "Nombre del trabajador",
    "percepciones": "Total percep.", "deducciones": "Total deduc.",
    "neto": "Neto pagado",
}


def normalizar(valor):
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(re.findall(r"[A-Z0-9]+", texto.upper()))


def clave(valor):
    texto = str(valor or "").strip()
    if re.fullmatch(r"\d+(?:\.0+)?", texto):
        return str(int(float(texto)))
    return normalizar(texto)


def importe(valor):
    if valor is None or str(valor).strip() == "":
        return None
    texto = str(valor).strip().replace(",", "").replace("$", "").strip()
    if texto in ("-", "- 0"):
        return Decimal("0.00")
    try:
        numero = Decimal(texto)
        if not numero.is_finite():
            return None
        return numero.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def extraer_texto_pdf(ruta):
    try:
        reader = PdfReader(ruta)
        if reader.is_encrypted:
            raise ValueError("El PDF está protegido. Proporciona un PDF sin contraseña.")
        return "\n".join(page.extract_text(extraction_mode="layout") or "" for page in reader.pages)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("No se pudo leer el PDF. Verifica que sea un archivo válido.") from error


def extraer_registros(texto, encabezados=None):
    lineas = texto.splitlines()
    registros = []
    patron = re.compile(r"^\s*(\d+)\s+(.+?)\s+(\d+(?:\.\d+)?)\s+([\d,.]+)\s+([\d,.]+)\s+([\d,.]+)\s+([\d,.]+)\s*$")
    for i, linea in enumerate(lineas):
        primero = patron.match(linea)
        if not primero:
            if re.match(r'^\s*\d{1,6}\s+[A-ZÁÉÍÓÚÑ]{2,}(?:\s+[A-ZÁÉÍÓÚÑ]{2,})+\s+\d', linea, re.I):
                raise ValueError('El PDF contiene un registro de trabajador con una estructura incompatible. Revisa el formato del reporte.')
            continue
        if i + 2 >= len(lineas):
            raise ValueError("El PDF contiene un registro incompleto.")
        segundo, tercero = lineas[i + 1].split(), lineas[i + 2].split()
        if len(segundo) != 9 or len(tercero) != 9:
            raise ValueError(f"No se pudo interpretar el registro con clave {primero[1]}.")
        try:
            valores = [primero[1], primero[2].strip()]
            valores += [float(x.replace(",", "")) for x in primero.groups()[2:]]
            valores += [float(x.replace(",", "")) for x in segundo]
            valores += tercero[:3] + [float(tercero[3]), float(tercero[4])] + tercero[5:]
        except ValueError as error:
            raise ValueError(f"Datos inválidos en el registro con clave {primero[1]}.") from error
        registros.append(dict(zip(encabezados or CAMPOS_PDF, valores)))
    if not registros:
        raise ValueError("No se encontraron trabajadores. El PDF debe contener texto y tener el formato de reporte de nómina compatible.")
    total = re.search(r"Total\s+de\s+registros\s+impresos\s*:\s*(\d+)", texto, re.I)
    if total and int(total[1]) != len(registros):
        raise ValueError(f"Extracción incompleta: el PDF indica {total[1]} registros y se extrajeron {len(registros)}.")
    return registros


def buscar_encabezados(hoja, columnas):
    requeridas = {k: normalizar(v) for k, v in columnas.items()}
    mejor_fila = {}
    for fila in hoja.iter_rows(min_row=1, max_row=min(hoja.max_row, 100)):
        encontrados = {}
        for celda in fila:
            for campo, nombre in requeridas.items():
                if normalizar(celda.value) == nombre:
                    if campo in encontrados:
                        raise ValueError(f"La columna '{columnas[campo]}' aparece más de una vez en el encabezado.")
                    encontrados[campo] = celda.column
        if len(encontrados) == len(requeridas):
            return fila[0].row, encontrados
        if len(encontrados) > len(mejor_fila):
            mejor_fila = encontrados
    faltantes = ', '.join(f"{campo}: '{nombre}'" for campo, nombre in columnas.items() if campo not in mejor_fila)
    raise ValueError(f"No se encontraron estas columnas del Excel en una misma fila de encabezados: {faltantes}. Revisa los nombres en la hoja seleccionada (primeras 100 filas).")


def validar_columnas_pdf(texto, columnas):
    """Resuelve nombres de las columnas en las tres líneas del encabezado."""
    opciones = dict(DEFAULT_COLUMNAS_PDF)
    desconocidas = set(columnas) - set(opciones)
    if desconocidas or any(not isinstance(v, str) or not normalizar(v) for v in columnas.values()):
        raise ValueError("columnas_pdf admite nombres de texto para clave, nombre, percepciones, deducciones y neto.")
    opciones.update(columnas)
    nombres = CAMPOS_PDF.copy()
    for campo, original in DEFAULT_COLUMNAS_PDF.items():
        nombres[CAMPOS_PDF.index(original)] = opciones[campo]
    normalizados = [normalizar(nombre) for nombre in nombres]
    if len(set(normalizados)) != len(normalizados):
        raise ValueError('Los encabezados configurados del PDF son ambiguos o están duplicados.')
    lineas = [normalizar(linea) for linea in texto.splitlines()]
    expresiones = [(i, re.compile(r'(?<![A-Z0-9])' + re.escape(nombre) + r'(?![A-Z0-9])'))
                    for i, nombre in enumerate(normalizados)]
    def columnas_linea(linea):
        candidatos = []
        for indice, expresion in expresiones:
            for coincidencia in expresion.finditer(linea):
                candidatos.append((coincidencia.start(), coincidencia.end(), indice))
        elegidos = []
        for inicio, fin, indice in sorted(candidatos, key=lambda c: (-(c[1] - c[0]), c[0])):
            if not any(inicio < otro_fin and fin > otro_inicio for otro_inicio, otro_fin, _ in elegidos):
                elegidos.append((inicio, fin, indice))
        return [indice for _, _, indice in sorted(elegidos)]
    for indice in range(len(lineas) - 2):
        grupos = [columnas_linea(lineas[indice + n]) for n in range(3)]
        if (len(grupos[0]) == 7 and set(grupos[0]) == set(range(7))
                and grupos[0][:2] == [0, 1]
                and len(grupos[1]) == 9 and set(grupos[1]) == set(range(7, 16))
                and grupos[2] == list(range(16, 25))):
            return opciones, [nombres[i] for grupo in grupos for i in grupo]
    faltantes = []
    for campo, nombre in opciones.items():
        expresion = re.compile(r'(?<![A-Z0-9])' + re.escape(normalizar(nombre)) + r'(?![A-Z0-9])')
        if not any(expresion.search(linea) for linea in lineas):
            faltantes.append(f"{campo}: '{nombre}'")
    if faltantes:
        raise ValueError('No se encontraron estas columnas del PDF: ' + ', '.join(faltantes) + '. Revisa los nombres configurados.')
    raise ValueError("La estructura del PDF no es compatible o sus encabezados son ambiguos. Se requiere el reporte de nómina con tres líneas por trabajador y 25 columnas.")


def comparar_nomina(pdf, excel, salida, hoja=None, columnas=None, salida_pdf=None, columnas_pdf=None):
    texto_pdf = extraer_texto_pdf(pdf)
    opciones_pdf, encabezados_pdf = validar_columnas_pdf(texto_pdf, columnas_pdf or {})
    registros = extraer_registros(texto_pdf, encabezados_pdf)
    opciones = dict(DEFAULT_COLUMNAS)
    if columnas:
        desconocidas = set(columnas) - set(opciones)
        if desconocidas or any(not isinstance(v, str) or not v.strip() for v in columnas.values()):
            raise ValueError("La configuración de columnas debe contener nombres válidos para clave, nombre, percepciones, deducciones y neto.")
        opciones.update(columnas)
    libro = load_workbook(excel)
    valores_libro = load_workbook(excel, data_only=True)
    if hoja is None:
        indice = 0
    elif isinstance(hoja, int):
        indice = hoja - 1
        if indice < 0 or indice >= len(libro.worksheets):
            raise ValueError("El número de hoja no existe. La numeración empieza en 1.")
    else:
        if hoja not in libro.sheetnames:
            raise ValueError("No existe la hoja indicada.")
        indice = libro.sheetnames.index(hoja)
    valores = valores_libro.worksheets[indice]
    nombre_hoja = valores.title
    encabezado, indices = buscar_encabezados(valores, opciones)
    campos = ('clave', 'nombre', 'percepciones', 'deducciones', 'neto')
    filas = []
    for numero in range(encabezado + 1, valores.max_row + 1):
        datos = [valores.cell(numero, indices[campo]).value for campo in campos]
        if datos[0] is not None and datos[1] is not None and normalizar(datos[1]):
            filas.append((datos, clave(datos[0])))
    conteo_excel = Counter(codigo for _, codigo in filas)
    conteo_pdf = Counter(clave(r[opciones_pdf['clave']]) for r in registros)
    pdf_por_clave = {clave(r[opciones_pdf['clave']]): r for r in registros}
    presentes_excel = set(conteo_excel)
    resultado = Workbook()
    destino = resultado.active
    destino.title = nombre_hoja
    destino.append(['Clave', 'Nombre completo', 'Total de percepciones',
                    'Total de deducciones', 'Neto final a pagar',
                    'Estado comparación', 'Detalle comparación'])
    destino.freeze_panes = 'A2'
    for col, ancho in enumerate((16, 38, 24, 24, 24, 22, 75), 1):
        destino.column_dimensions[get_column_letter(col)].width = ancho
    resumen = Counter()
    def escribir(datos, estado, detalle, color=None):
        destino.append(datos + [estado, detalle])
        for celda in destino[destino.max_row]:
            celda.font = Font(name='Calibri', size=11, color='000000')
            if color:
                celda.fill = PatternFill('solid', fgColor=color)
        resumen[estado] += 1
    for datos, codigo in filas:
        registro = pdf_por_clave.get(codigo)
        if conteo_excel[codigo] > 1 or conteo_pdf[codigo] > 1:
            escribir(datos, 'DISCREPANCIA', 'Clave duplicada; requiere revisión.', 'FFF2CC')
        elif registro is None:
            escribir(datos, 'SOLO EN EXCEL', 'Clave no encontrada en el PDF.', 'FF0000')
        else:
            diferencias = []
            if sorted(normalizar(datos[1]).split()) != sorted(normalizar(registro[opciones_pdf['nombre']]).split()):
                diferencias.append(f"nombre: Excel {datos[1]}, PDF {registro[opciones_pdf['nombre']]}")
            for campo, posicion in (('percepciones', 2), ('deducciones', 3), ('neto', 4)):
                valor_excel = importe(datos[posicion])
                valor_pdf = importe(registro[opciones_pdf[campo]])
                if valor_excel is None or valor_pdf is None:
                    diferencias.append(f'{campo}: valor vacío o inválido')
                elif valor_excel != valor_pdf:
                    diferencias.append(f'{campo}: Excel {valor_excel}, PDF {valor_pdf}')
            estado = 'DISCREPANCIA' if diferencias else 'MATCH COMPLETO'
            escribir(datos, estado, '; '.join(diferencias), 'FFF2CC' if diferencias else None)
    for registro in registros:
        codigo = clave(registro[opciones_pdf['clave']])
        if codigo in presentes_excel:
            continue
        datos = [registro[opciones_pdf[campo]] for campo in campos]
        if conteo_pdf[codigo] > 1:
            escribir(datos, 'DISCREPANCIA', 'Clave duplicada en el PDF; requiere revisión.', 'FFF2CC')
        else:
            escribir(datos, 'SOLO EN PDF', 'Clave no encontrada en el Excel.', 'FF0000')
    for celda in destino[1]:
        celda.font = Font(name='Calibri', size=11, bold=True, color='000000')
    destino.auto_filter.ref = destino.dimensions
    if salida_pdf:
        extraido = Workbook()
        hoja_extraida = extraido.active
        hoja_extraida.title = 'PDF extraído'
        hoja_extraida.append(encabezados_pdf)
        for registro in registros:
            hoja_extraida.append([registro[c] for c in encabezados_pdf])
        hoja_extraida.freeze_panes = 'A2'
        hoja_extraida.auto_filter.ref = hoja_extraida.dimensions
        for n, nombre in enumerate(encabezados_pdf, 1):
            hoja_extraida.column_dimensions[get_column_letter(n)].width = 35 if n == 2 else max(15, len(nombre) + 2)
            hoja_extraida.cell(1, n).font = Font(bold=True, color='000000')
        extraido.save(salida_pdf)
        extraido.close()
    resultado.save(salida)
    resultado.close()
    libro.close()
    valores_libro.close()
    return dict(resumen)
