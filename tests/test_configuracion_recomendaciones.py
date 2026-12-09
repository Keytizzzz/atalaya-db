"""Pruebas de Configuración y Recomendaciones (Unidad 4).

    python -m unittest discover tests
"""
import unittest
from datetime import datetime, timedelta

from app.servicios.configuracion_servidor import ErrorConfiguracion, evaluar, validar_cambio
from app.servicios.recomendaciones import CHEQUEOS, armar, revisar_base, revisar_instancia

AHORA = datetime(2026, 12, 3, 10, 0)
INFO = {"nucleos": 4, "memoria_total_mb": 8192}


def opcion(nombre, valor, en_uso=None):
    return {"nombre": nombre, "valor": valor, "en_uso": valor if en_uso is None else en_uso,
            "minimo": 0, "maximo": 2147483647}


class PruebasConfiguracion(unittest.TestCase):
    def test_memoria_por_omision_no_cumple(self):
        f = evaluar([opcion("max server memory (MB)", 2147483647)], INFO)[0]
        self.assertFalse(f["cumple"])
        self.assertEqual(f["recomendado"], 6963)      # 8192 - 15 % (1228.8)
        self.assertEqual(f["categoria"], "Memoria")

    def test_umbral_paralelismo(self):
        self.assertFalse(evaluar([opcion("cost threshold for parallelism", 5)], INFO)[0]["cumple"])
        self.assertTrue(evaluar([opcion("cost threshold for parallelism", 50)], INFO)[0]["cumple"])

    def test_maxdop(self):
        self.assertTrue(evaluar([opcion("max degree of parallelism", 0)], INFO)[0]["cumple"])
        self.assertFalse(evaluar([opcion("max degree of parallelism", 0)], {"nucleos": 16, "memoria_total_mb": 1})[0]["cumple"])

    def test_seguridad_y_pendiente_de_reinicio(self):
        f = evaluar([opcion("xp_cmdshell", 1, en_uso=0)], INFO)[0]
        self.assertFalse(f["cumple"])
        self.assertTrue(f["pendiente_reinicio"])

    def test_opcion_sin_regla(self):
        self.assertIsNone(evaluar([opcion("user connections", 0)], INFO)[0]["cumple"])

    def test_validar_rango(self):
        fila = {"nombre": "x", "minimo": 0, "maximo": 32767}
        self.assertEqual(validar_cambio(fila, "50"), 50)
        for malo in ("abc", "-1", "40000"):
            with self.assertRaises(ErrorConfiguracion):
                validar_cambio(fila, malo)


BASE = {"nombre": "Tienda", "modelo": "FULL", "page_verify": "CHECKSUM", "auto_shrink": False, "auto_close": False,
        "auto_update_stats": True, "compatibilidad": 160, "compatibilidad_motor": 160, "propietario": "sa",
        "ultimo_completo": AHORA - timedelta(hours=2), "ultimo_log": AHORA - timedelta(hours=1), "vlf": 20,
        "archivos_porcentaje": [], "log_logico": "Tienda_log", "ruta_respaldo": "/b/"}


class PruebasRecomendaciones(unittest.TestCase):
    def test_base_sana(self):
        self.assertEqual(revisar_base(BASE, AHORA), [])

    def test_varios_problemas(self):
        mala = dict(BASE, ultimo_completo=None, page_verify="NONE", auto_shrink=True, propietario="ana",
                    compatibilidad=120, archivos_porcentaje=["Tienda"], vlf=500)
        self.assertEqual(revisar_base(mala, AHORA), ["SIN_RESPALDO", "PAGE_VERIFY", "AUTO_SHRINK",
                                                     "CRECIMIENTO_PORCENTAJE", "MUCHOS_VLF", "COMPATIBILIDAD",
                                                     "PROPIETARIO"])

    def test_log_sin_respaldo_solo_en_full(self):
        sin_log = dict(BASE, ultimo_log=None)
        self.assertIn("LOG_SIN_RESPALDO", revisar_base(sin_log, AHORA))
        self.assertNotIn("LOG_SIN_RESPALDO", revisar_base(dict(sin_log, modelo="SIMPLE"), AHORA))

    def test_script_escapa_nombres(self):
        r = armar("AUTO_SHRINK", dict(BASE, nombre="Mi]Base"), "Mi]Base")
        self.assertEqual(r["script"], "ALTER DATABASE [Mi]]Base] SET AUTO_SHRINK OFF WITH NO_WAIT;")
        self.assertTrue(r["aplicable"])

    def test_instancia(self):
        inst = {"archivos_tempdb": 1, "archivos_tempdb_ideal": 4, "max_memoria": 2147483647, "ruta_datos": "/d/",
                "memoria_recomendada": 6000}
        self.assertEqual(revisar_instancia(inst), ["TEMPDB_ARCHIVOS", "MEMORIA_SIN_LIMITE"])
        script = armar("TEMPDB_ARCHIVOS", inst)["script"]
        self.assertEqual(script.count("ADD FILE"), 3)

    def test_todas_tienen_textos(self):
        for codigo, (sev, titulo, _, explicacion, _) in CHEQUEOS.items():
            self.assertIn(sev, ("alta", "media", "baja"), codigo)
            self.assertTrue(titulo and explicacion, codigo)


if __name__ == "__main__":
    unittest.main()
