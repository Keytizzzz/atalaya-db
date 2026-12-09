"""Pruebas de Documentación automática del esquema (extra).

    python -m unittest discover tests
"""
import unittest
from datetime import datetime

from app.servicios.documentacion import a_markdown, armar, diagrama_mermaid

AHORA = datetime(2026, 12, 3)
TABLAS = [{"object_id": 1, "esquema": "dbo", "nombre": "clientes", "descripcion": "Clientes de la tienda", "filas": 2000,
           "creada": AHORA, "modificada": AHORA},
          {"object_id": 2, "esquema": "dbo", "nombre": "ventas", "descripcion": None, "filas": 50000,
           "creada": AHORA, "modificada": AHORA}]


def col(oid, nombre, tipo="int", pk=0, **k):
    return dict({"object_id": oid, "column_id": 1, "nombre": nombre, "tipo": tipo, "max_length": 4, "precision": 10,
                 "scale": 0, "nulo": not pk, "identidad": bool(pk), "por_omision": None, "descripcion": None, "pk": pk}, **k)


COLUMNAS = [col(1, "id_cliente", pk=1), col(1, "correo", "nvarchar", max_length=300, descripcion="Correo de contacto"),
            col(2, "id_venta", pk=1), col(2, "id_cliente"), col(2, "total", "decimal", precision=12, scale=2)]
LLAVES = [{"nombre": "FK_ventas_clientes", "object_id": 2, "columna": "id_cliente", "ref_esquema": "dbo",
           "ref_tabla": "clientes", "ref_columna": "id_cliente"}]
INDICES = [{"object_id": 1, "nombre": "PK_clientes", "tipo": "CLUSTERED", "unico": True, "pk": True, "columnas": "id_cliente"}]
OBJETOS = [{"esquema": "dbo", "nombre": "sp_Ventas", "tipo": "SQL_STORED_PROCEDURE", "creada": AHORA, "modificada": AHORA,
            "codigo": "CREATE PROCEDURE dbo.sp_Ventas AS SELECT 1", "descripcion": None}]

class PruebasDocumentacion(unittest.TestCase):
    def setUp(self):
        self.doc = armar("TiendaDemo", [dict(t) for t in TABLAS], [dict(c) for c in COLUMNAS], LLAVES, INDICES, OBJETOS)

    def test_estructura(self):
        self.assertEqual(self.doc["total_columnas"], 5)
        self.assertEqual(self.doc["documentadas"], 1)
        ventas = self.doc["tablas"][1]
        self.assertEqual(ventas["columnas"][1]["fk"], "dbo.clientes.id_cliente")
        self.assertEqual(ventas["columnas"][2]["tipo_legible"], "decimal(12,2)")
        self.assertEqual(self.doc["tablas"][0]["columnas"][1]["tipo_legible"], "nvarchar(150)")
        self.assertIn("Procedimientos almacenados", self.doc["objetos"])

    def test_diagrama(self):
        d = diagrama_mermaid(self.doc)
        self.assertTrue(d.startswith("erDiagram"))
        self.assertIn("int id_cliente PK", d)
        self.assertIn('dbo_clientes ||--o{ dbo_ventas : "id_cliente"', d)

    def test_markdown(self):
        md = a_markdown(self.doc, "SQL Uno")
        self.assertIn("# Diccionario de datos · TiendaDemo", md)
        self.assertIn("| correo | nvarchar(150) | Sí |  |  | Correo de contacto |", md)
        self.assertIn("FK → dbo.clientes.id_cliente", md)
        self.assertIn("```mermaid", md)


if __name__ == "__main__":
    unittest.main()
