"""Pruebas de monitoreo (Unidad 6): log de errores, trazas y predicciones.

    python -m unittest discover tests
"""
import unittest
from datetime import date, datetime, timedelta

from app.servicios.monitoreo_errores import nivel, parsear_log
from app.servicios.predicciones import (advertencias, conteos_diarios, prediccion_cpu, prediccion_disco,
                                        prediccion_errores)
from app.servicios.trazas_xe import correlacionar, parsear_ring_buffer

T = datetime(2026, 11, 14, 10, 21, 7)

LOG = [
    {"LogDate": T, "ProcessInfo": "Logon", "Text": "Error: 18456, Severity: 14, State: 8."},
    {"LogDate": T, "ProcessInfo": "Logon", "Text": "Login failed for user 'sa'. Reason: Password did not match. [CLIENT: 172.17.0.1]"},
    {"LogDate": T + timedelta(minutes=1), "ProcessInfo": "spid52", "Text": "Error: 50000, Severity: 16, State: 1."},
    {"LogDate": T + timedelta(minutes=1), "ProcessInfo": "spid52", "Text": "Atalaya DB: error de prueba"},
    {"LogDate": T + timedelta(minutes=2), "ProcessInfo": "Server", "Text": "SQL Server is starting at normal priority."},
]

RING = """<RingBufferTarget>
 <event name="sql_batch_completed" timestamp="2026-11-14T18:21:07.310Z">
  <data name="duration"><value>15000</value></data>
  <data name="batch_text"><value>SELECT * FROM dbo.ventas WHERE total &gt; 900</value></data>
  <action name="database_name"><value>TiendaDemo</value></action>
  <action name="server_principal_name"><value>sa</value></action>
  <action name="client_app_name"><value>SSMS</value></action>
 </event>
 <event name="object_altered" timestamp="2026-11-14T18:21:08.000Z">
  <data name="ddl_phase"><value>0</value><text>Begin</text></data>
  <data name="object_name"><value>vw_resumen_ventas</value></data>
  <action name="database_name"><value>TiendaDemo</value></action>
 </event>
 <event name="object_altered" timestamp="2026-11-14T18:21:08.050Z">
  <data name="ddl_phase"><value>1</value><text>Commit</text></data>
  <data name="object_name"><value>vw_resumen_ventas</value></data>
  <action name="database_name"><value>TiendaDemo</value></action>
  <action name="server_principal_name"><value>sa</value></action>
 </event>
 <event name="error_reported" timestamp="2026-11-14T18:21:09.000Z">
  <data name="error_number"><value>208</value></data>
  <data name="severity"><value>16</value></data>
  <data name="message"><value>Invalid object name 'dbo.tabla_que_no_existe'.</value></data>
  <action name="database_name"><value>TiendaDemo</value></action>
 </event>
</RingBufferTarget>"""


class PruebasLogErrores(unittest.TestCase):
    def test_une_error_y_mensaje(self):
        eventos = parsear_log(LOG)
        self.assertEqual(len(eventos), 2)
        self.assertEqual(eventos[0]["id_error"], 18456)
        self.assertEqual(eventos[0]["severidad"], 14)
        self.assertEqual(eventos[0]["origen"], "Logon")
        self.assertIn("Login failed", eventos[0]["mensaje"])
        self.assertEqual(eventos[1]["mensaje"], "Atalaya DB: error de prueba")

    def test_niveles(self):
        self.assertEqual(nivel(21)[0], "Fatal")
        self.assertEqual(nivel(17)[0], "Recursos / motor")
        self.assertEqual(nivel(14)[0], "Seguridad")
        self.assertEqual(nivel(16)[0], "Seguridad")
        self.assertEqual(nivel(11)[0], "Usuario")


class PruebasTrazas(unittest.TestCase):
    def test_parsea_y_ajusta_hora(self):
        eventos = parsear_ring_buffer(RING, desfase_minutos=-480)
        self.assertEqual([e["evento"] for e in eventos], ["sql_batch_completed", "object_altered", "error_reported"])
        self.assertEqual(eventos[0]["fecha_evento"], datetime(2026, 11, 14, 10, 21, 7, 310000))
        self.assertEqual(eventos[0]["duracion_ms"], 15)
        self.assertEqual(eventos[0]["login"], "sa")
        self.assertEqual(eventos[1]["objeto"], "vw_resumen_ventas")
        self.assertIn("Error 208", eventos[2]["texto_sql"])

    def test_correlaciona_con_objetos(self):
        eventos = correlacionar(parsear_ring_buffer(RING), {"TiendaDemo": ["dbo.ventas", "dbo.clientes"]})
        self.assertEqual(eventos[0]["objeto"], "dbo.ventas")
        self.assertEqual(eventos[1]["objeto"], "vw_resumen_ventas")      # ya traía su objeto

    def test_xml_vacio(self):
        self.assertEqual(parsear_ring_buffer(None), [])


class PruebasPredicciones(unittest.TestCase):
    def test_disco_se_llena(self):
        inicio = datetime(2026, 11, 1)
        historia = [(inicio + timedelta(days=d), 1000 + 100 * d) for d in range(10)]
        p = prediccion_disco(historia, disco_libre_mb=500)
        self.assertAlmostEqual(p["por_dia"], 100, places=1)
        self.assertAlmostEqual(p["dias_para_llenar"], 5, places=1)
        self.assertEqual(p["color"], "danger")

    def test_errores_en_aumento(self):
        p = prediccion_errores([0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6])
        self.assertGreater(p["pendiente"], 0)
        self.assertIn(p["color"], ("warning", "danger"))

    def test_errores_estables(self):
        self.assertEqual(prediccion_errores([2] * 14)["color"], "success")

    def test_cpu(self):
        p = prediccion_cpu([10 + 3 * h for h in range(24)])
        self.assertEqual(p["en_24h"], 100)
        self.assertEqual(p["color"], "danger")

    def test_advertencias_ordenadas(self):
        adv = advertencias({"estado_conexion": "OK", "monitoreo_activo": False},
                           {"dias_para_llenar": 3, "por_dia": 10, "color": "danger"}, None, None)
        self.assertEqual(adv[0][0], "danger")
        self.assertEqual(adv[1][0], "warning")

    def test_conteos_diarios_rellena_con_ceros(self):
        hoy = date(2026, 11, 14)
        conteos = conteos_diarios([{"dia": date(2026, 11, 14), "n": 4}, {"dia": date(2026, 11, 12), "n": 1}], 4, hoy)
        self.assertEqual(conteos, [0, 1, 0, 4])


if __name__ == "__main__":
    unittest.main()
