"""Pruebas del Control de acceso (Unidad 6 · Seguridad).

    python -m unittest discover tests
"""
import unittest
from datetime import date, datetime, timedelta

from app.core.seguridad import validar_fortaleza
from app.servicios.control_acceso import estado_cuenta, password_temporal, puede_modificar, validar_datos

AHORA = datetime(2026, 11, 14, 10, 0)


class PruebasEstado(unittest.TestCase):
    def test_estados(self):
        base = {"activo": True, "fecha_expiracion": None, "bloqueado_hasta": None}
        self.assertEqual(estado_cuenta(base, AHORA), "Activa")
        self.assertEqual(estado_cuenta(dict(base, activo=False), AHORA), "Deshabilitada")
        self.assertEqual(estado_cuenta(dict(base, fecha_expiracion=date(2026, 11, 1)), AHORA), "Expirada")
        self.assertEqual(estado_cuenta(dict(base, fecha_expiracion=date(2026, 11, 18)), AHORA), "Por expirar")
        self.assertEqual(estado_cuenta(dict(base, bloqueado_hasta=AHORA + timedelta(minutes=5)), AHORA), "Bloqueada")

    def test_deshabilitada_tiene_prioridad(self):
        u = {"activo": False, "fecha_expiracion": date(2026, 1, 1), "bloqueado_hasta": AHORA + timedelta(hours=1)}
        self.assertEqual(estado_cuenta(u, AHORA), "Deshabilitada")


class PruebasPassword(unittest.TestCase):
    def test_temporal_cumple_la_politica(self):
        for _ in range(50):
            pw = password_temporal()
            self.assertEqual(len(pw), 12)
            self.assertEqual(validar_fortaleza(pw), [])

    def test_temporales_distintas(self):
        self.assertEqual(len({password_temporal() for _ in range(20)}), 20)


class PruebasValidacion(unittest.TestCase):
    def test_campos_requeridos(self):
        errores = validar_datos({"nombre": "", "correo": "", "id_rol": ""}, [1, 2])
        self.assertEqual(set(errores), {"nombre", "correo", "id_rol"})

    def test_correo_y_fecha(self):
        errores = validar_datos({"nombre": "Ana", "correo": "ana@", "id_rol": "2", "fecha_expiracion": "2020-01-01"},
                                [1, 2], hoy=date(2026, 11, 14))
        self.assertIn("correo", errores)
        self.assertIn("fecha_expiracion", errores)

    def test_correo_duplicado(self):
        errores = validar_datos({"nombre": "Ana", "correo": "ana@x.com", "id_rol": "2"}, [1, 2], correo_duplicado=True)
        self.assertEqual(errores, {"correo": "Ya existe una cuenta con ese correo."})

    def test_datos_correctos(self):
        self.assertEqual(validar_datos({"nombre": "Ana", "correo": "ana@x.com", "id_rol": "2",
                                        "fecha_expiracion": "2027-01-01"}, [1, 2], hoy=date(2026, 11, 14)), {})


class PruebasReglas(unittest.TestCase):
    admin = {"id_usuario": 1, "rol": "Administrador", "activo": True}
    otro_admin = {"id_usuario": 2, "rol": "Administrador", "activo": True}
    usuario = {"id_usuario": 3, "rol": "Usuario", "activo": True}

    def test_no_puede_eliminarse_a_si_mismo(self):
        self.assertIsNotNone(puede_modificar(1, self.admin, 2, "eliminar"))
        self.assertIsNotNone(puede_modificar(1, self.admin, 2, "deshabilitar"))

    def test_no_puede_quitarse_el_rol(self):
        self.assertIsNotNone(puede_modificar(1, self.admin, 2, "cambiar_rol", nuevo_rol_es_admin=False))

    def test_ultimo_administrador(self):
        self.assertIsNotNone(puede_modificar(1, self.otro_admin, 1, "deshabilitar"))
        self.assertIsNone(puede_modificar(1, self.otro_admin, 2, "deshabilitar"))

    def test_usuario_normal(self):
        self.assertIsNone(puede_modificar(1, self.usuario, 1, "eliminar"))


if __name__ == "__main__":
    unittest.main()
