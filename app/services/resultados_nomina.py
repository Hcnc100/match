"""Archivos temporales de resultados accesibles mediante identificadores aleatorios."""
import os
import secrets
import shutil
import threading
import time
from datetime import datetime, timezone


class ResultadosNomina:
    def __init__(self, ttl_segundos=3600):
        if ttl_segundos <= 0:
            raise ValueError('La vigencia de los resultados debe ser positiva.')
        self.ttl_segundos = ttl_segundos
        self._resultados = {}
        self._lock = threading.RLock()

    def registrar(self, directorio):
        identificador = secrets.token_urlsafe(32)
        expira = time.time() + self.ttl_segundos
        with self._lock:
            self._resultados[identificador] = (directorio, expira)
        timer = threading.Timer(self.ttl_segundos, self.eliminar, args=(identificador,))
        timer.daemon = True
        timer.start()
        return identificador, datetime.fromtimestamp(expira, timezone.utc).isoformat()

    def obtener(self, identificador, tipo):
        archivos = {'comparacion': 'comparacion_nomina.xlsx', 'pdf': 'nomina_extraida_pdf.xlsx'}
        if tipo not in archivos:
            return None
        with self._lock:
            dato = self._resultados.get(identificador)
            if dato is None:
                return None
            directorio, expira = dato
            if time.time() >= expira:
                self.eliminar(identificador)
                return None
            ruta = os.path.join(directorio, archivos[tipo])
            return ruta if os.path.isfile(ruta) else None

    def eliminar(self, identificador):
        with self._lock:
            dato = self._resultados.pop(identificador, None)
        if dato:
            shutil.rmtree(dato[0], ignore_errors=True)


resultados_nomina = ResultadosNomina(int(os.getenv('NOMINA_RESULT_TTL_SECONDS', '3600')))
