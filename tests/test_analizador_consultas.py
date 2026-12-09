"""Pruebas de las reglas heurísticas de Consultas optimizadas (Unidad 4).

    python -m unittest discover tests
"""
import unittest

from app.servicios.analizador_consultas import (estimar_mejora, revisar_plan, revisar_texto, script_indice,
                                                tablas_mencionadas)

PLAN = """<ShowPlanXML xmlns="http://schemas.microsoft.com/sqlserver/2004/07/showplan"><BatchSequence><Batch><Statements>
<StmtSimple><QueryPlan>
  <MissingIndexes><MissingIndexGroup Impact="87.5">
    <MissingIndex Database="[TiendaDemo]" Schema="[dbo]" Table="[ventas]">
      <ColumnGroup Usage="EQUALITY"><Column Name="[id_cliente]" ColumnId="2"/></ColumnGroup>
      <ColumnGroup Usage="INCLUDE"><Column Name="[total]" ColumnId="5"/></ColumnGroup>
    </MissingIndex>
  </MissingIndexGroup></MissingIndexes>
  <RelOp PhysicalOp="Clustered Index Scan" LogicalOp="Clustered Index Scan"/>
  <ScalarOperator ScalarString="CONVERT_IMPLICIT(nvarchar(50),[x],0)"/>
</QueryPlan></StmtSimple></Statements></Batch></BatchSequence></ShowPlanXML>"""


class PruebasReglasTexto(unittest.TestCase):
    def test_select_estrella(self):
        self.assertIn("SELECT_ESTRELLA", revisar_texto("SELECT * FROM dbo.ventas"))
        self.assertIn("SELECT_ESTRELLA", revisar_texto("SELECT TOP (10) v.* FROM dbo.ventas v"))
        self.assertNotIn("SELECT_ESTRELLA", revisar_texto("SELECT COUNT(*) FROM dbo.ventas"))

    def test_funcion_en_filtro(self):
        self.assertIn("FUNCION_EN_FILTRO", revisar_texto("SELECT id FROM v WHERE YEAR(v.fecha) = @anio"))
        self.assertIn("FUNCION_EN_FILTRO", revisar_texto("SELECT id FROM c WHERE UPPER(nombre) LIKE 'A%'"))
        self.assertNotIn("FUNCION_EN_FILTRO", revisar_texto("SELECT id FROM v WHERE fecha >= '2026-01-01'"))

    def test_like_con_comodin_inicial(self):
        self.assertIn("LIKE_COMODIN_INICIAL", revisar_texto("WHERE nombre LIKE '%' + @texto + '%'"))
        self.assertIn("LIKE_COMODIN_INICIAL", revisar_texto("WHERE nombre LIKE N'%perez'"))
        self.assertNotIn("LIKE_COMODIN_INICIAL", revisar_texto("WHERE nombre LIKE 'Perez%'"))

    def test_cursor_y_nocount(self):
        texto = "CREATE PROCEDURE p AS DECLARE c CURSOR FOR SELECT id FROM t"
        problemas = revisar_texto(texto, es_procedimiento=True)
        self.assertIn("CURSOR", problemas)
        self.assertIn("SIN_NOCOUNT", problemas)
        self.assertNotIn("SIN_NOCOUNT", revisar_texto("CREATE PROCEDURE p AS SET NOCOUNT ON; SELECT 1",
                                                      es_procedimiento=True))

    def test_comentarios_no_cuentan(self):
        self.assertEqual(revisar_texto("-- SELECT * FROM t\nSELECT id FROM t /* LIKE '%x' */"), [])


class PruebasPlan(unittest.TestCase):
    def test_plan_detecta_indice_escaneo_y_conversion(self):
        problemas, indices = revisar_plan(PLAN)
        self.assertEqual(problemas, ["INDICE_FALTANTE", "ESCANEO_TABLA", "CONVERSION_IMPLICITA"])
        self.assertEqual(indices[0]["tabla"], "ventas")
        self.assertEqual(indices[0]["impacto"], 87.5)
        self.assertIn("ON [dbo].[ventas] ([id_cliente])", script_indice(indices[0]))
        self.assertIn("INCLUDE ([total])", script_indice(indices[0]))

    def test_plan_vacio_o_invalido(self):
        self.assertEqual(revisar_plan(None), ([], []))
        self.assertEqual(revisar_plan("<no es xml"), ([], []))


class PruebasMejora(unittest.TestCase):
    def test_combinacion_de_pesos(self):
        # 1 - (0.9 * 0.8) = 28 %
        self.assertEqual(estimar_mejora(["SELECT_ESTRELLA", "FUNCION_EN_FILTRO"]), 28)

    def test_indice_usa_impacto_con_tope(self):
        self.assertEqual(estimar_mejora(["INDICE_FALTANTE"], impacto_indice=95), 60)

    def test_todos_los_problemas(self):
        # 1 - (0.9 · 0.8 · 0.85 · 0.85 · 0.4 · 0.9 · 0.9 · 0.9) = 85 % (nunca pasa del tope de 90 %)
        todos = ["SELECT_ESTRELLA", "FUNCION_EN_FILTRO", "LIKE_COMODIN_INICIAL", "CURSOR",
                 "INDICE_FALTANTE", "ESCANEO_TABLA", "CONVERSION_IMPLICITA", "ESTADISTICAS_VIEJAS"]
        self.assertEqual(estimar_mejora(todos, impacto_indice=99), 85)

    def test_tablas_mencionadas(self):
        tablas = ["dbo.ventas", "dbo.clientes", "dbo.productos"]
        self.assertEqual(tablas_mencionadas("SELECT * FROM dbo.ventas v JOIN clientes c ON 1=1", tablas),
                         ["dbo.ventas", "dbo.clientes"])


if __name__ == "__main__":
    unittest.main()
