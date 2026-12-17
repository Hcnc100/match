# Comparación de nómina

`POST /comparacion-nomina` recibe `multipart/form-data` y responde un JSON con dos enlaces de descarga independientes:

- `comparacion_nomina.xlsx` contiene una sola hoja con los cinco campos comparados, el estado y el detalle.
- `nomina_extraida_pdf.xlsx` contiene los 25 campos extraídos del PDF, con una fila por trabajador.

```json
{
  "id": "identificador-aleatorio",
  "expira_en": "2026-12-17T22:00:00+00:00",
  "archivos": {
    "comparacion": {"nombre": "comparacion_nomina.xlsx", "url": "/comparacion-nomina/identificador-aleatorio/archivos/comparacion"},
    "pdf_convertido": {"nombre": "nomina_extraida_pdf.xlsx", "url": "/comparacion-nomina/identificador-aleatorio/archivos/pdf"}
  }
}
```

El frontend debe resolver las URL relativas contra la URL base del backend y solicitar cada archivo mediante GET. Los enlaces pueden usarse más de una vez hasta su vencimiento. La vigencia predeterminada es de 3600 segundos y se configura con `NOMINA_RESULT_TTL_SECONDS`. Una vez vencidos se eliminan y las descargas responden 404. El almacenamiento es local y temporal de la instancia, por lo que un reinicio o solicitudes dirigidas a otra instancia pueden impedir su descarga. Los enlaces permiten acceder a información personal y deben tratarse como confidenciales.

| Campo | Tipo | Descripción |
| --- | --- | --- |
| `pdf` | Archivo | Reporte de nómina en PDF con texto seleccionable. |
| `excel` | Archivo | Libro `.xlsx` que se usará como base. |
| `hoja_nombre` | Texto opcional | Nombre exacto de la hoja del Excel. |
| `hoja_numero` | Entero opcional | Número de hoja comenzando en 1. |
| `columnas_excel` | Texto JSON opcional | Nombres de columnas en la hoja Excel. |
| `columnas_pdf` | Texto JSON opcional | Nombres de los encabezados del PDF en el formato admitido. |
| `columnas` | Texto JSON opcional | Nombre anterior de `columnas_excel`, conservado por compatibilidad. |

Si no se especifica una hoja se utiliza la primera. Envía nombre o número, no ambos. Los encabezados se buscan en las primeras 100 filas.

Ejemplo de `columnas_excel` que puede enviarse como un campo de formulario:

```json
{"clave":"Clave", "nombre":"Nombre completo", "percepciones":"Total de percepciones", "deducciones":"Total de deducciones", "neto":"Neto final a pagar"}
```

Los cinco nombres del ejemplo son los valores predeterminados. Se pueden enviar solo los que deban cambiar. La clave identifica al trabajador y después se compara el nombre por sus palabras, sin distinguir el orden, mayúsculas, acentos, puntuación ni espacios repetidos. Una diferencia en el nombre se informa como discrepancia. Las claves numéricas se comparan por su valor.

Los valores predeterminados de `columnas_pdf` son:

```json
{"clave":"Clave", "nombre":"Nombre del trabajador", "percepciones":"Total percep.", "deducciones":"Total deduc.", "neto":"Neto pagado"}
```

Se pueden especificar parcialmente los nombres del PDF, por ejemplo `{"percepciones":"Total perc."}`. El servicio identifica los encabezados y utiliza esos nombres para comparar los registros extraídos. En el Excel generado se conservan los encabezados detectados del PDF. Los importes numéricos pueden cambiar de orden dentro de su misma línea del formato admitido. Se requiere el reporte de tres líneas y 25 columnas, con clave y nombre al inicio de la primera línea y los datos de identificación en el orden original de la tercera. No se admite mover columnas entre líneas, un formato diferente o un PDF escaneado. Si los encabezados no pueden identificarse sin ambigüedad, se devuelve un error 422.

El resultado contiene una sola hoja con clave, nombre, percepciones, deducciones, neto, estado y detalle. Las primeras cinco columnas muestran los valores del Excel y, en filas exclusivas del PDF, muestran los del PDF. Se eliminan los colores originales y el texto es negro. El Excel extraído del PDF se descarga por separado.

- `MATCH COMPLETO`: nombre, percepciones, deducciones y neto coinciden para la misma clave.
- `DISCREPANCIA`: nombre o importes distintos, importes faltantes o clave duplicada. La fila se marca en amarillo.
- `SOLO EN PDF`: trabajador sin coincidencia en Excel. La fila agregada se marca en rojo.
- `SOLO EN EXCEL`: trabajador sin coincidencia en el PDF. La fila se marca en rojo.

Las filas duplicadas se señalan para revisión y no se asignan automáticamente. El Excel debe tener valores calculados guardados para las columnas de importes cuando estas contienen fórmulas. Una celda vacía o sin resultado calculado se marca como discrepancia. El formato del PDF debe coincidir con el reporte de nómina de tres líneas por trabajador. Los PDF escaneados no están soportados. Si el PDF indica el número de registros, se verifica contra la extracción.

Ejemplo:

```bash
curl -X POST http://localhost:8080/comparacion-nomina \
  -F "pdf=@nomina.pdf" -F "excel=@nomina.xlsx" \
  -F "hoja_numero=1" \
  -F 'columnas_excel={"nombre":"Nombre completo"}' \
  -F 'columnas_pdf={"percepciones":"Total percep."}' \
  --output respuesta_nomina.json
```

Los archivos están limitados a 50 MB cada uno. Una entrada inválida produce 400 o 422, una carga demasiado grande 413 y el límite de solicitudes puede responder 429.

Ante una estructura de PDF incompatible o una columna configurada que no se encuentra, el servidor responde con código 422 y un JSON `{"detail":"..."}`. El mensaje identifica el archivo y, cuando se puede determinar, los nombres de las columnas faltantes. Estas validaciones ocurren antes de generar los archivos de salida. El frontend puede mostrar directamente `detail` al usuario.
