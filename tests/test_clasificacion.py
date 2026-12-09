"""Pruebas de Clasificación de datos (Unidad 6 · Seguridad).

    python -m unittest discover tests
"""
import unittest

from app.servicios.clasificacion import (enmascarar, luhn, sentencia_clasificar, sentencia_quitar, sugerir,
                                         tipo_por_contenido, tipo_por_nombre)

class PruebasDeteccion(unittest.TestCase):
    def test_por_nombre(self):
        self.assertEqual(tipo_por_nombre("correo"), "Contact Info")
        self.assertEqual(tipo_por_nombre("RFC"), "National ID")
        self.assertEqual(tipo_por_nombre("numero_tarjeta"), "Credit Card")
        self.assertEqual(tipo_por_nombre("password_hash"), "Credentials")
        self.assertIsNone(tipo_por_nombre("existencia"))
        self.assertIsNone(tipo_por_nombre("linea"))          # no confundir con INE

    def test_luhn(self):
        self.assertTrue(luhn("4111111111111111"))
        self.assertTrue(luhn("4111 1111 1111 1111"))
        self.assertFalse(luhn("4111111111111112"))
        self.assertFalse(luhn("1234"))

    def test_por_contenido(self):
        self.assertEqual(tipo_por_contenido(["a@x.com", "b@y.mx", "c@z.org", "nada"])[0], "Contact Info")
        self.assertEqual(tipo_por_contenido(["XAXX000001AB1", "GODE561231GR8", "XAXX000002AB1"])[0], "National ID")
        self.assertEqual(tipo_por_contenido(["4111111111111111", "5500000000000004", "340000000000009"])[0], "Credit Card")
        self.assertIsNone(tipo_por_contenido(["Tijuana", "Mexicali", "Ensenada"])[0])
        self.assertIsNone(tipo_por_contenido(["a@x.com"])[0])      # muy pocos valores

    def test_confianza(self):
        self.assertEqual(sugerir("correo", ["a@x.com", "b@x.com", "c@x.com"])["confianza"], "Alta")
        self.assertEqual(sugerir("dato_extra", ["a@x.com", "b@x.com", "c@x.com"])["confianza"], "Media")
        self.assertEqual(sugerir("numero_tarjeta", ["4152000000000001"] * 3)["confianza"], "Baja")
        self.assertIsNone(sugerir("ciudad", ["Tijuana", "Tecate", "Rosarito"]))

    def test_enmascarar(self):
        self.assertEqual(enmascarar("cliente1@correo.com"), "cl******@correo.com")
        self.assertEqual(enmascarar("6640000001"), "66******01")
        self.assertNotIn("0000", enmascarar("4152000000000001"))


class PruebasSentencias(unittest.TestCase):
    def test_clasificar(self):
        sql = sentencia_clasificar("dbo", "clientes", "correo", "Confidential", "Contact Info", "MEDIUM")
        self.assertEqual(sql, "ADD SENSITIVITY CLASSIFICATION TO [dbo].[clientes].[correo] "
                              "WITH (LABEL = 'Confidential', INFORMATION_TYPE = 'Contact Info', RANK = MEDIUM);")

    def test_valores_no_permitidos(self):
        with self.assertRaises(ValueError):
            sentencia_clasificar("dbo", "t", "c", "Inventada", "Contact Info", "LOW")
        with self.assertRaises(ValueError):
            sentencia_clasificar("dbo", "t", "c", "Public", "Contact Info", "LOW; DROP TABLE x")

    def test_quitar_escapa(self):
        self.assertEqual(sentencia_quitar("dbo", "t]", "c"), "DROP SENSITIVITY CLASSIFICATION FROM [dbo].[t]]].[c];")


if __name__ == "__main__":
    unittest.main()
