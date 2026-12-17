import os
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from app.services.comparacion_nomina import comparar_nomina, extraer_registros, validar_columnas_pdf


TEXTO = '''
Clave Nombre del trabajador Días trabajados Sueldo Otras percep. Total percep. Neto pagado
Total en especie Salario por Hora Total IMSS Horas por día Total ISR Subs. Empleo Otras deduc. Total deduc. T. Efectivo
N.S.S. RFC CURP Sal.Diario S.D.I. D. Jornada F. Alta Tipo salario U.T. Laboradas
 11  MUÑOZ RUIZ JAIME ALBERTO  15.21  4,791.00  0.00  4,791.00  3,640.00
 0.00  39.38  0.00  8  0.00  0.00  1,151.00  1,151.00  3,640.00
30027804266 MURJ780824IVA MURJ780824HDFXZM01 315.04 332.2878 Completa 01/10/2020 Fijo Día
 44 CHANTES JARAMILLO MARTHA 15.21 4,791.00 0.00 4,791.00 4,791.00
 0.00 39.38 0.00 8 0.00 0.00 0.00 0.00 4,791.00
02188868398 CAJM650311FM9 CAJM650311MPLHRR04 315.04 332.2878 Completa 16/02/2021 Fijo Día
Total de registros impresos : 2
'''


class NominaTests(unittest.TestCase):
    def test_validar_nombres_pdf_personalizados(self):
        texto = TEXTO.replace('Total percep.', 'Total perc.')
        valores, encabezados = validar_columnas_pdf(texto, {'percepciones': 'Total perc.'})
        self.assertEqual(valores['percepciones'], 'Total perc.')
        self.assertIn('Total perc.', encabezados)
        with self.assertRaisesRegex(ValueError, "columnas del PDF: percepciones: 'No existe'"):
            validar_columnas_pdf(texto, {'percepciones': 'No existe'})
        with self.assertRaisesRegex(ValueError, 'columnas_pdf admite'):
            validar_columnas_pdf(texto, {'otra': 'Clave'})

    def test_registros_pdf_y_ceros_iniciales(self):
        registros = extraer_registros(TEXTO)
        self.assertEqual(len(registros), 2)
        self.assertEqual(registros[0]['Total deduc.'], 1151)
        self.assertEqual(registros[1]['N.S.S.'], '02188868398')
        with self.assertRaisesRegex(ValueError, 'incompleta'):
            extraer_registros(TEXTO.replace('impresos : 2', 'impresos : 3'))

    def test_estructura_pdf_incompatible(self):
        texto = TEXTO.replace('N.S.S. RFC CURP Sal.Diario S.D.I. D. Jornada F. Alta Tipo salario U.T. Laboradas', 'Datos personales en otro formato')
        with self.assertRaisesRegex(ValueError, 'estructura del PDF no es compatible'):
            validar_columnas_pdf(texto, {})
        texto = TEXTO.replace('15.21  4,791.00  0.00  4,791.00  3,640.00', '15.21  4,791.00')
        with self.assertRaisesRegex(ValueError, 'estructura incompatible'):
            extraer_registros(texto)

    def test_columna_excel_faltante_sin_generar_resultados(self):
        with tempfile.TemporaryDirectory() as carpeta:
            entrada = os.path.join(carpeta, 'entrada.xlsx')
            salida = os.path.join(carpeta, 'salida.xlsx')
            libro = Workbook()
            libro.active.append(['Clave', 'Nombre completo', 'Total de percepciones', 'Deducciones', 'Neto final a pagar'])
            libro.save(entrada)
            with patch('app.services.comparacion_nomina.extraer_texto_pdf', return_value=TEXTO):
                with self.assertRaisesRegex(ValueError, "deducciones: 'Total de deducciones'"):
                    comparar_nomina('in.pdf', entrada, salida)
            self.assertFalse(os.path.exists(salida))

    def test_clave_orden_de_nombre_y_neto(self):
        with tempfile.TemporaryDirectory() as carpeta:
            entrada = os.path.join(carpeta, 'entrada.xlsx')
            salida = os.path.join(carpeta, 'salida.xlsx')
            libro = Workbook()
            libro.active.append(['Clave', 'Nombre completo', 'Total de percepciones', 'Total de deducciones', 'Neto final a pagar'])
            libro.active.append([11, 'JAIME ALBERTO MUÑOZ RUIZ', 4791, 1151, 3600])
            libro.active.append([44, 'MARTHA CHANTES JARAMILLO', 4791, 0, 4791])
            libro.create_sheet('No incluida')
            libro.save(entrada)
            with patch('app.services.comparacion_nomina.extraer_texto_pdf', return_value=TEXTO):
                resumen = comparar_nomina('in.pdf', entrada, salida)
            self.assertEqual(resumen, {'DISCREPANCIA': 1, 'MATCH COMPLETO': 1})
            resultado = load_workbook(salida)
            self.assertEqual(len(resultado.sheetnames), 1)
            hoja = resultado.active
            self.assertEqual(hoja.max_column, 7)
            self.assertIn('neto: Excel 3600.00, PDF 3640.00', hoja['G2'].value)
            self.assertNotIn('nombre:', hoja['G2'].value)
            self.assertEqual(hoja['F3'].value, 'MATCH COMPLETO')
            for fila in hoja:
                for celda in fila:
                    self.assertEqual(celda.font.color.rgb[-6:], '000000')

    def test_comparacion_y_colores(self):
        with tempfile.TemporaryDirectory() as carpeta:
            entrada = os.path.join(carpeta, 'entrada.xlsx')
            salida = os.path.join(carpeta, 'salida.xlsx')
            salida_pdf = os.path.join(carpeta, 'pdf.xlsx')
            libro = Workbook()
            hoja = libro.active
            hoja.title = 'Nomina'
            hoja.append(['Título'])
            hoja.append(['Clave', 'Nombre completo', 'Total de percepciones', 'Total de deducciones', 'Neto final a pagar'])
            hoja.append([11, 'MUNOZ RUIZ  JAIME ALBERTO', 4791, 1150, 3640])
            hoja['A3'].fill = PatternFill('solid', fgColor='00FF00')
            hoja.append([99, 'OTRO TRABAJADOR', 100, 0, 100])
            libro.save(entrada)
            with patch('app.services.comparacion_nomina.extraer_texto_pdf', return_value=TEXTO):
                resumen = comparar_nomina('in.pdf', entrada, salida, hoja='Nomina', salida_pdf=salida_pdf)
            self.assertEqual(resumen, {'DISCREPANCIA': 1, 'SOLO EN EXCEL': 1, 'SOLO EN PDF': 1})
            resultado = load_workbook(salida)
            hoja = resultado['Nomina']
            self.assertEqual(hoja['A2'].fill.fgColor.rgb[-6:], 'FFF2CC')
            self.assertEqual(hoja['A3'].fill.fgColor.rgb[-6:], 'FF0000')
            self.assertEqual(hoja['A4'].fill.fgColor.rgb[-6:], 'FF0000')
            self.assertEqual(hoja['F2'].value, 'DISCREPANCIA')
            self.assertEqual(resultado.sheetnames, ['Nomina'])
            extraido = load_workbook(salida_pdf)
            self.assertEqual(extraido.sheetnames, ['PDF extraído'])
            self.assertEqual(extraido.active.max_row, 3)
            self.assertEqual(extraido.active['Q3'].value, '02188868398')
            self.assertEqual(extraido.active['O2'].value, 1151)

    def test_duplicados_no_son_match_completo(self):
        with tempfile.TemporaryDirectory() as carpeta:
            entrada = os.path.join(carpeta, 'entrada.xlsx')
            salida = os.path.join(carpeta, 'salida.xlsx')
            libro = Workbook()
            hoja = libro.active
            hoja.append(['Clave', 'Nombre completo', 'Total de percepciones', 'Total de deducciones', 'Neto final a pagar'])
            for _ in range(2):
                hoja.append([11, 'MUÑOZ RUIZ JAIME ALBERTO', 4791, 1151, 3640])
            libro.save(entrada)
            with patch('app.services.comparacion_nomina.extraer_texto_pdf', return_value=TEXTO):
                resumen = comparar_nomina('in.pdf', entrada, salida)
            self.assertEqual(resumen['DISCREPANCIA'], 2)
            self.assertNotIn('MATCH COMPLETO', resumen)

    def test_columnas_pdf_y_excel_renombradas_y_reordenadas(self):
        texto = TEXTO.replace('Otras percep. Total percep.', 'Percepciones totales Otras percep.')
        texto = texto.replace('Otras deduc. Total deduc.', 'Deducciones totales Otras deduc.')
        texto = texto.replace('4,791.00  0.00  4,791.00', '4,791.00  4,791.00  0.00')
        texto = texto.replace('1,151.00  1,151.00', '1,151.00  0.00')
        with tempfile.TemporaryDirectory() as carpeta:
            entrada = os.path.join(carpeta, 'entrada.xlsx')
            salida = os.path.join(carpeta, 'salida.xlsx')
            extraido = os.path.join(carpeta, 'pdf.xlsx')
            libro = Workbook()
            libro.active.append(['Identificador', 'Empleado', 'Ingreso total', 'Deducciones', 'Neto final a pagar'])
            libro.active.append([11, 'MUÑOZ RUIZ JAIME ALBERTO', 4791, 1151, 3640])
            libro.save(entrada)
            with patch('app.services.comparacion_nomina.extraer_texto_pdf', return_value=texto):
                resumen = comparar_nomina('in.pdf', entrada, salida,
                    columnas={'clave': 'Identificador', 'nombre': 'Empleado', 'percepciones': 'Ingreso total', 'deducciones': 'Deducciones'},
                    salida_pdf=extraido,
                    columnas_pdf={'percepciones': 'Percepciones totales', 'deducciones': 'Deducciones totales'})
            self.assertEqual(resumen['MATCH COMPLETO'], 1)
            hoja = load_workbook(extraido).active
            nombres = [c.value for c in hoja[1]]
            self.assertEqual(hoja.cell(2, nombres.index('Deducciones totales') + 1).value, 1151)
            self.assertEqual(hoja.cell(2, nombres.index('Otras deduc.') + 1).value, 0)



if __name__ == '__main__':
    unittest.main()
