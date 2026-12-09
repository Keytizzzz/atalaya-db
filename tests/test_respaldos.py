"""Pruebas del módulo de Respaldo y recuperación (Unidad 5).

    python -m unittest discover tests
"""
import unittest
from datetime import datetime
from decimal import Decimal as D

from app.servicios.respaldos import (ErrorRespaldo, cadena_restauracion, construir_respaldo,
                                     construir_restauracion, nombre_archivo, respaldos_a_limpiar, validar_carpeta)


def r(id_, tipo, first, last, uuid=None, base=None, copy=False, dia=1):
    return {"backup_set_id": id_, "tipo": tipo, "first_lsn": D(first), "last_lsn": D(last), "backup_set_uuid": uuid,
            "differential_base_guid": base, "is_copy_only": copy, "position": 1,
            "archivo": f"/respaldos/{id_}.bak", "fecha_fin": datetime(2026, 11, dia)}


#   1 completo (A) ── 2 log ── 3 log ── 4 diferencial(A) ── 5 log ── 6 log
HISTORIAL = [
    r(1, "D", 100, 200, uuid="A"),
    r(2, "L", 150, 300),
    r(3, "L", 300, 400),
    r(4, "I", 350, 450, uuid="B", base="A"),
    r(5, "L", 400, 500),
    r(6, "L", 500, 600),
]


class PruebasSentencias(unittest.TestCase):
    def test_respaldo_completo_con_opciones(self):
        sql, desc = construir_respaldo("TiendaDemo", "COMPLETO", "/b/x.bak", compresion=True, cifrado=True)
        self.assertTrue(sql.startswith("BACKUP DATABASE [TiendaDemo] TO DISK = N'/b/x.bak'"))
        self.assertIn("COMPRESSION", sql)
        self.assertIn("ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = [AtalayaRespaldoCert])", sql)
        self.assertIn("Cifrado AES-256", desc)

    def test_diferencial(self):
        sql, _ = construir_respaldo("Tienda", "DIFERENCIAL", "/b/x.dif", compresion=False)
        self.assertIn("DIFFERENTIAL", sql)
        self.assertIn("NO_COMPRESSION", sql)

    def test_diferencial_no_puede_ser_copy_only(self):
        with self.assertRaises(ErrorRespaldo):
            construir_respaldo("Tienda", "DIFERENCIAL", "/b/x.dif", copy_only=True)

    def test_log_sin_truncar_es_copy_only(self):
        sql, desc = construir_respaldo("Tienda", "LOG", "/b/x.trn", truncar_log=False)
        self.assertTrue(sql.startswith("BACKUP LOG [Tienda]"))
        self.assertIn("COPY_ONLY", sql)
        self.assertIn("Sin truncar el log", desc)

    def test_nombres_con_comillas_se_escapan(self):
        sql, _ = construir_respaldo("Mi]Base", "COMPLETO", "/b/o'k.bak")
        self.assertIn("[Mi]]Base]", sql)
        self.assertIn("N'/b/o''k.bak'", sql)

    def test_nombre_de_archivo(self):
        ruta = nombre_archivo("/var/opt/mssql/backup", "Tienda", "LOG", datetime(2026, 11, 14, 10, 30, 5))
        self.assertEqual(ruta, "/var/opt/mssql/backup/Tienda_LOG_20261114_103005.trn")
        self.assertTrue(nombre_archivo("C:\\Resp", "T", "COMPLETO").startswith("C:\\Resp\\T_COMPLETO_"))

    def test_carpeta_invalida(self):
        for mala in ("", "respaldos", "/tmp/../etc", "/x'; DROP"):
            with self.assertRaises(ErrorRespaldo):
                validar_carpeta(mala)
        self.assertEqual(validar_carpeta("\\\\nas\\respaldos"), "\\\\nas\\respaldos")


class PruebasCadena(unittest.TestCase):
    def ids(self, cadena):
        return [x["backup_set_id"] for x in cadena]

    def test_completo_solo(self):
        self.assertEqual(self.ids(cadena_restauracion(HISTORIAL, 1)), [1])

    def test_diferencial_usa_su_completo(self):
        self.assertEqual(self.ids(cadena_restauracion(HISTORIAL, 4)), [1, 4])

    def test_log_antes_del_diferencial(self):
        self.assertEqual(self.ids(cadena_restauracion(HISTORIAL, 3)), [1, 2, 3])

    def test_log_despues_del_diferencial(self):
        self.assertEqual(self.ids(cadena_restauracion(HISTORIAL, 6)), [1, 4, 5, 6])

    def test_hueco_en_los_logs(self):
        incompleto = [x for x in HISTORIAL if x["backup_set_id"] not in (4, 5)]
        with self.assertRaises(ErrorRespaldo):
            cadena_restauracion(incompleto, 6)

    def test_sentencias_de_restauracion(self):
        sql = construir_restauracion(cadena_restauracion(HISTORIAL, 6), "Tienda", reemplazar=True)
        self.assertEqual(len(sql), 4)
        self.assertIn("REPLACE", sql[0])
        self.assertTrue(all("NORECOVERY" in s for s in sql[:-1]))
        self.assertIn("WITH FILE = 1, RECOVERY", sql[-1])
        self.assertTrue(sql[-1].startswith("RESTORE LOG [Tienda]"))

    def test_restaurar_como_base_nueva_usa_move(self):
        sql = construir_restauracion([HISTORIAL[0]], "Tienda_copia", movimientos=[("Tienda", "/d/Tienda_copia.mdf")])
        self.assertIn("MOVE N'Tienda' TO N'/d/Tienda_copia.mdf'", sql[0])
        self.assertNotIn("REPLACE", sql[0])


class PruebasLimpieza(unittest.TestCase):
    def test_conserva_el_ultimo_completo_y_lo_posterior(self):
        candidatos = [{"base_datos": "T", "fecha_fin": datetime(2026, 11, d), "archivo": str(d)} for d in (1, 2, 3, 4)]
        quedan = respaldos_a_limpiar(candidatos, {"T": datetime(2026, 11, 3)})
        self.assertEqual([c["archivo"] for c in quedan], ["1", "2"])


if __name__ == "__main__":
    unittest.main()
