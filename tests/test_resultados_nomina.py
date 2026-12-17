import os
import tempfile
import time
import unittest
from unittest.mock import patch

from app.services.resultados_nomina import ResultadosNomina


class ResultadosNominaTests(unittest.TestCase):
    def test_descargas_independientes_y_caducidad(self):
        with tempfile.TemporaryDirectory() as base:
            directorio = os.path.join(base, 'resultado')
            os.mkdir(directorio)
            for nombre in ('comparacion_nomina.xlsx', 'nomina_extraida_pdf.xlsx'):
                with open(os.path.join(directorio, nombre), 'wb') as archivo:
                    archivo.write(nombre.encode())
            gestor = ResultadosNomina(ttl_segundos=3600)
            identificador, expira = gestor.registrar(directorio)
            self.assertTrue(expira.endswith('+00:00'))
            self.assertTrue(gestor.obtener(identificador, 'comparacion').endswith('comparacion_nomina.xlsx'))
            self.assertTrue(gestor.obtener(identificador, 'pdf').endswith('nomina_extraida_pdf.xlsx'))
            self.assertIsNone(gestor.obtener(identificador, '../comparacion'))
            self.assertIsNone(gestor.obtener('identificador-invalido', 'pdf'))
            with patch('app.services.resultados_nomina.time.time', return_value=time.time() + 3601):
                self.assertIsNone(gestor.obtener(identificador, 'pdf'))
            self.assertFalse(os.path.exists(directorio))

    def test_vigencia_invalida(self):
        with self.assertRaises(ValueError):
            ResultadosNomina(ttl_segundos=0)


if __name__ == '__main__':
    unittest.main()
