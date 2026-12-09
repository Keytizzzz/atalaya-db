"""Pruebas de Desempeño (Unidad 4): árbol de bloqueos y significado de esperas.

    python -m unittest discover tests
"""
import unittest

from app.servicios.desempeno import arbol_bloqueos, significado


def s(sid, bloqueada_por=0):
    return {"session_id": sid, "blocking_session_id": bloqueada_por}

class PruebasBloqueos(unittest.TestCase):
    def test_head_blocker_con_cadena(self):
        # 55 bloquea a 60; 60 bloquea a 61 y 62; 70 no participa
        cabezas = arbol_bloqueos([s(55), s(60, 55), s(61, 60), s(62, 60), s(70)])
        self.assertEqual(len(cabezas), 1)
        self.assertEqual(cabezas[0]["session_id"], 55)
        self.assertEqual(sorted(cabezas[0]["bloqueadas"]), [60, 61, 62])
        self.assertEqual(cabezas[0]["directas"], [60])

    def test_dos_head_blockers_ordenados(self):
        cabezas = arbol_bloqueos([s(51), s(52, 51), s(80), s(81, 80), s(82, 80)])
        self.assertEqual([c["session_id"] for c in cabezas], [80, 51])

    def test_head_blocker_inactivo(self):
        # El que bloquea puede no aparecer en la lista (sesión dormida con transacción abierta)
        cabezas = arbol_bloqueos([s(60, 99)])
        self.assertEqual(cabezas[0]["session_id"], 99)

    def test_sin_bloqueos(self):
        self.assertEqual(arbol_bloqueos([s(51), s(52)]), [])

    def test_significado_de_esperas(self):
        self.assertIn("Bloqueos", significado("LCK_M_X")[0])
        self.assertIn("disco", significado("PAGEIOLATCH_SH")[0])
        self.assertEqual(significado("DESCONOCIDA")[1], "")


if __name__ == "__main__":
    unittest.main()
