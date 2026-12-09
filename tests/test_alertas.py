"""Pruebas de Alertas (Unidad 6): condiciones, ciclo de vida y mensajes.

    python -m unittest discover tests
"""
import unittest

from app.servicios.alertas import cumple, decidir, describir

class PruebasAlertas(unittest.TestCase):
    def test_condiciones(self):
        self.assertTrue(cumple(90, ">", 85))
        self.assertFalse(cumple(85, ">", 85))
        self.assertTrue(cumple(10, "<", 15))
        self.assertFalse(cumple(None, ">", 0))

    def test_ciclo_de_vida(self):
        self.assertEqual(decidir(True, False), "disparar")
        self.assertEqual(decidir(True, True), "mantener")
        self.assertEqual(decidir(False, True), "resolver")
        self.assertIsNone(decidir(False, False))

    def test_mensaje(self):
        r = {"nombre": "CPU alto", "metrica": "cpu", "operador": ">", "umbral": 85}
        self.assertEqual(describir(r, 92.0), "CPU alto: CPU de SQL Server = 92% (mayor que 85%)")


if __name__ == "__main__":
    unittest.main()
