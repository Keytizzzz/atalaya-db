"""Análisis de consultas y procedimientos (Unidad 4 · Operación y mantenimiento).

Atalaya DB revisa dos fuentes de cada instancia:

  1. El código de los objetos programables (procedimientos, funciones, vistas y
     disparadores) guardado en sys.sql_modules de cada base de datos de usuario.
  2. Las consultas más costosas que siguen en la caché de planes
     (sys.dm_exec_query_stats + su plan de ejecución en XML).

Sobre ese texto y ese plan se aplican REGLAS HEURÍSTICAS PROPIAS DEL EQUIPO:

  Código                     Qué detecta                                   Peso
  -------------------------  --------------------------------------------  ------
  SELECT_ESTRELLA            SELECT * (lee columnas que no se usan)          10 %
  FUNCION_EN_FILTRO          YEAR(col) = ..., UPPER(col) = ... en WHERE      20 %
  LIKE_COMODIN_INICIAL       LIKE '%texto' (no puede usar un índice)         15 %
  CURSOR                     DECLARE ... CURSOR (procesa fila por fila)      15 %
  SIN_NOCOUNT                Procedimiento sin SET NOCOUNT ON                 2 %
  INDICE_FALTANTE            El motor sugiere un índice (MissingIndex)   impacto del motor (máx. 60 %)
  ESCANEO_TABLA              Table Scan / Clustered Index Scan en el plan    10 %
  CONVERSION_IMPLICITA       CONVERT_IMPLICIT en el plan                     10 %
  ESTADISTICAS_VIEJAS        Tablas con > 20 % de filas modificadas desde
                             la última actualización de estadísticas         10 %

PORCENTAJE ESTIMADO DE MEJORA
  Cada problema "ahorra" su peso sobre lo que queda de costo, como si se
  corrigieran uno tras otro:      mejora = 1 - Π (1 - peso_i)
  El resultado se limita a 90 % porque ninguna corrección deja una consulta en costo cero.
"""
import re
import xml.etree.ElementTree as ET

from app.core.conector import consultar

# ---------------------------------------------------------------- reglas
REGLAS = {
    "SELECT_ESTRELLA": {
        "titulo": "Uso de SELECT *",
        "peso": 10,
        "explicacion": "Se leen y envían todas las columnas aunque no se usen. Aumenta las lecturas, "
                       "el tráfico de red e impide aprovechar índices que cubran la consulta.",
        "solucion": "Escribe solo las columnas que necesitas: SELECT col1, col2 FROM ...",
    },
    "FUNCION_EN_FILTRO": {
        "titulo": "Función aplicada a una columna en el filtro",
        "peso": 20,
        "explicacion": "Al envolver la columna en una función (YEAR, UPPER, CONVERT...) el motor tiene que "
                       "calcularla fila por fila y no puede buscar en un índice (la condición no es SARGable).",
        "solucion": "Reescribe la condición como un rango sobre la columna original. Ejemplo: "
                    "WHERE fecha >= '2026-01-01' AND fecha < '2027-01-01' en lugar de WHERE YEAR(fecha) = 2026.",
    },
    "LIKE_COMODIN_INICIAL": {
        "titulo": "LIKE con comodín al inicio",
        "peso": 15,
        "explicacion": "Un patrón que empieza con % obliga a revisar todas las filas; el índice solo sirve "
                       "cuando se conoce el inicio del texto.",
        "solucion": "Busca por prefijo (LIKE 'texto%') o usa búsqueda de texto completo (CONTAINS).",
    },
    "CURSOR": {
        "titulo": "Uso de cursores",
        "peso": 15,
        "explicacion": "Los cursores procesan fila por fila; SQL Server está optimizado para operar por conjuntos.",
        "solucion": "Sustituye el ciclo por una sola sentencia UPDATE/INSERT ... SELECT basada en conjuntos.",
    },
    "SIN_NOCOUNT": {
        "titulo": "Procedimiento sin SET NOCOUNT ON",
        "peso": 2,
        "explicacion": "Cada sentencia envía al cliente el mensaje 'n filas afectadas', tráfico innecesario.",
        "solucion": "Agrega SET NOCOUNT ON; como primera línea del procedimiento.",
    },
    "INDICE_FALTANTE": {
        "titulo": "Índice faltante sugerido por el motor",
        "peso": 0,          # se toma del impacto que calcula el optimizador
        "explicacion": "El optimizador de SQL Server detectó que un índice reduciría el costo de esta consulta.",
        "solucion": "Revisa y crea el índice sugerido (ver script). Evalúa su costo en escrituras antes de crearlo.",
    },
    "ESCANEO_TABLA": {
        "titulo": "Escaneo completo de tabla",
        "peso": 10,
        "explicacion": "El plan recorre la tabla completa (Table Scan / Clustered Index Scan) en lugar de buscar.",
        "solucion": "Agrega un índice sobre las columnas del filtro o del JOIN, o haz el filtro más selectivo.",
    },
    "CONVERSION_IMPLICITA": {
        "titulo": "Conversión implícita de tipos",
        "peso": 10,
        "explicacion": "Se comparan datos de tipos distintos (por ejemplo VARCHAR contra NVARCHAR) y el motor "
                       "convierte la columna fila por fila, lo que impide usar índices.",
        "solucion": "Usa en parámetros y variables el mismo tipo de dato que la columna.",
    },
    "ESTADISTICAS_VIEJAS": {
        "titulo": "Estadísticas desactualizadas",
        "peso": 10,
        "explicacion": "Más del 20 % de las filas cambió desde la última actualización de estadísticas; "
                       "el optimizador puede estimar mal y elegir un plan lento.",
        "solucion": "Ejecuta UPDATE STATISTICS sobre las tablas indicadas (o sp_updatestats).",
    },
}

MEJORA_MAXIMA = 90

_FUNCIONES = r"YEAR|MONTH|DAY|DATEPART|DATENAME|UPPER|LOWER|LTRIM|RTRIM|TRIM|CONVERT|CAST|ISNULL|COALESCE|SUBSTRING|LEFT|RIGHT|LEN|DATEDIFF|ABS"
_RE_SELECT_ESTRELLA = re.compile(r"\bSELECT\s+(?:DISTINCT\s+)?(?:TOP\s*\(?\s*\d+\s*\)?\s*(?:PERCENT\s+)?)?(?:\w+\.)?\*", re.I)
_RE_FUNCION_FILTRO = re.compile(
    rf"\b(?:WHERE|AND|OR|ON)\s+\(?\s*(?:{_FUNCIONES})\s*\(\s*(?:\w+\s*,\s*)?\[?[A-Za-z_][\w\.\[\]]*\]?\s*(?:,[^)]*)?\)\s*(?:=|<|>|<=|>=|<>|!=|\bIN\b|\bBETWEEN\b|\bLIKE\b)",
    re.I)
_RE_LIKE_INICIAL = re.compile(r"\bLIKE\s+(?:N?'%|'%'\s*\+|N'%'\s*\+)", re.I)
_RE_CURSOR = re.compile(r"\bDECLARE\s+@?\w+\s+(?:INSENSITIVE\s+|SCROLL\s+)?CURSOR\b", re.I)
_RE_NOCOUNT = re.compile(r"\bSET\s+NOCOUNT\s+ON\b", re.I)
_RE_COMENTARIOS = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)

NS = {"p": "http://schemas.microsoft.com/sqlserver/2004/07/showplan"}


# ---------------------------------------------------------------- reglas puras (se prueban sin servidor)
def quitar_comentarios(texto: str) -> str:
    return _RE_COMENTARIOS.sub(" ", texto or "")


def revisar_texto(texto: str, es_procedimiento=False):
    """Aplica las reglas de texto. Regresa una lista de códigos de problema."""
    limpio = quitar_comentarios(texto)
    problemas = []
    if _RE_SELECT_ESTRELLA.search(limpio):
        problemas.append("SELECT_ESTRELLA")
    if _RE_FUNCION_FILTRO.search(limpio):
        problemas.append("FUNCION_EN_FILTRO")
    if _RE_LIKE_INICIAL.search(limpio):
        problemas.append("LIKE_COMODIN_INICIAL")
    if _RE_CURSOR.search(limpio):
        problemas.append("CURSOR")
    if es_procedimiento and not _RE_NOCOUNT.search(limpio):
        problemas.append("SIN_NOCOUNT")
    return problemas


def revisar_plan(plan_xml: str):
    """Revisa el plan de ejecución en XML.

    Regresa (problemas, indices) donde indices es una lista de diccionarios con
    la tabla, las columnas sugeridas y el impacto estimado por el optimizador.
    """
    problemas, indices = [], []
    if not plan_xml:
        return problemas, indices
    try:
        raiz = ET.fromstring(plan_xml)
    except ET.ParseError:
        return problemas, indices

    for grupo in raiz.iter(f"{{{NS['p']}}}MissingIndexGroup"):
        impacto = float(grupo.get("Impact", 0))
        for mi in grupo.iter(f"{{{NS['p']}}}MissingIndex"):
            columnas = {"EQUALITY": [], "INEQUALITY": [], "INCLUDE": []}
            for cg in mi.iter(f"{{{NS['p']}}}ColumnGroup"):
                uso = cg.get("Usage")
                columnas.setdefault(uso, []).extend(c.get("Name") for c in cg.iter(f"{{{NS['p']}}}Column"))
            indices.append({
                "base_datos": (mi.get("Database") or "").strip("[]"),
                "esquema": (mi.get("Schema") or "").strip("[]"),
                "tabla": (mi.get("Table") or "").strip("[]"),
                "igualdad": columnas["EQUALITY"], "desigualdad": columnas["INEQUALITY"],
                "incluir": columnas["INCLUDE"], "impacto": round(impacto, 1),
            })
    if indices:
        problemas.append("INDICE_FALTANTE")

    operaciones = {op.get("PhysicalOp") for op in raiz.iter(f"{{{NS['p']}}}RelOp")}
    if operaciones & {"Table Scan", "Clustered Index Scan"}:
        problemas.append("ESCANEO_TABLA")
    if "CONVERT_IMPLICIT" in plan_xml:
        problemas.append("CONVERSION_IMPLICITA")
    return problemas, indices


def script_indice(indice: dict) -> str:
    """Arma el CREATE INDEX sugerido (las columnas de igualdad van primero)."""
    llave = [c for c in indice["igualdad"] + indice["desigualdad"] if c]
    nombre = "IX_" + indice["tabla"] + "_" + "_".join(c.strip("[]") for c in llave)[:80]
    sql = (f"CREATE NONCLUSTERED INDEX [{nombre}]\n"
           f"    ON [{indice['esquema']}].[{indice['tabla']}] ({', '.join(llave)})")
    if indice["incluir"]:
        sql += f"\n    INCLUDE ({', '.join(indice['incluir'])})"
    return sql + ";"


def estimar_mejora(problemas, impacto_indice=0):
    """Combina los pesos de los problemas encontrados: mejora = 1 - Π(1 - peso)."""
    restante = 1.0
    for codigo in set(problemas):
        peso = min(60, impacto_indice) if codigo == "INDICE_FALTANTE" else REGLAS[codigo]["peso"]
        restante *= (1 - peso / 100)
    return min(MEJORA_MAXIMA, round((1 - restante) * 100))


def tablas_mencionadas(texto: str, tablas_conocidas):
    """Regresa las tablas (esquema.nombre) de la BD que aparecen en el texto."""
    limpio = quitar_comentarios(texto).lower()
    encontradas = []
    for completo in tablas_conocidas:
        corto = completo.split(".")[-1].lower()
        if re.search(rf"(?<![\w@#]){re.escape(corto)}(?![\w])", limpio):
            encontradas.append(completo)
    return encontradas


# ---------------------------------------------------------------- consultas a la instancia
def _q(nombre):
    return "[" + nombre.replace("]", "]]") + "]"


def bases_analizables(conn, excluidas=()):
    filas = consultar(conn, """
        SELECT name FROM sys.databases
        WHERE database_id > 4 AND source_database_id IS NULL AND state_desc = 'ONLINE'
          AND name <> 'AtalayaMeta' ORDER BY name""")
    return [f["name"] for f in filas if f["name"] not in set(excluidas)]


def consultar_en_bd(conn, bd, sql):
    """Ejecuta una consulta dentro del contexto de otra base de datos.

    [bd].sys.sp_executesql corre el texto como si se hubiera hecho USE [bd],
    sin cambiar la base de datos de la conexión.
    """
    return consultar(conn, f"EXEC {_q(bd)}.sys.sp_executesql N'{sql.replace(chr(39), chr(39) * 2)}'")


def objetos_programables(conn, bd):
    return consultar_en_bd(conn, bd, """
        SELECT o.object_id, s.name + '.' + o.name AS objeto, o.type_desc AS tipo, m.definition AS texto
        FROM sys.sql_modules m
        JOIN sys.objects o ON o.object_id = m.object_id
        JOIN sys.schemas s ON s.schema_id = o.schema_id
        WHERE o.is_ms_shipped = 0 AND o.type IN ('P', 'FN', 'IF', 'TF', 'V', 'TR')
        ORDER BY o.name""")


def estadisticas_viejas(conn, bd, porcentaje=20):
    """Tablas de usuario con más del 'porcentaje' de filas modificadas desde la última actualización."""
    return {f["tabla"]: f for f in consultar_en_bd(conn, bd, f"""
        SELECT s.name + '.' + t.name AS tabla,
               MAX(sp.modification_counter) AS modificaciones, MAX(sp.rows) AS filas,
               MIN(sp.last_updated) AS ultima_actualizacion
        FROM sys.tables t
        JOIN sys.schemas s ON s.schema_id = t.schema_id
        JOIN sys.stats st ON st.object_id = t.object_id
        CROSS APPLY sys.dm_db_stats_properties(st.object_id, st.stats_id) sp
        WHERE t.is_ms_shipped = 0 AND sp.rows > 0
        GROUP BY s.name, t.name
        HAVING MAX(sp.modification_counter) * 100.0 / MAX(sp.rows) > {int(porcentaje)}""")}


def tablas_de_bd(conn, bd):
    return [f["tabla"] for f in consultar_en_bd(conn, bd, """
        SELECT s.name + '.' + t.name AS tabla FROM sys.tables t
        JOIN sys.schemas s ON s.schema_id = t.schema_id WHERE t.is_ms_shipped = 0""")]


def consultas_costosas(conn, limite=50):
    """Sentencias más costosas en CPU de la caché de planes (solo bases de usuario)."""
    return consultar(conn, f"""
        SET NOCOUNT ON;
        SELECT TOP ({int(limite)})
            DB_NAME(pa.dbid) AS base_datos,
            OBJECT_SCHEMA_NAME(st.objectid, st.dbid) + '.' + OBJECT_NAME(st.objectid, st.dbid) AS objeto,
            SUBSTRING(st.text, (qs.statement_start_offset / 2) + 1,
                ((CASE qs.statement_end_offset WHEN -1 THEN DATALENGTH(st.text)
                  ELSE qs.statement_end_offset END - qs.statement_start_offset) / 2) + 1) AS texto,
            qs.execution_count AS ejecuciones,
            qs.total_worker_time / 1000 AS cpu_ms,
            qs.total_logical_reads AS lecturas,
            qs.total_elapsed_time / 1000 AS duracion_ms,
            qp.query_plan AS plan_xml
        FROM sys.dm_exec_query_stats qs
        CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
        CROSS APPLY (SELECT CONVERT(INT, value) AS dbid FROM sys.dm_exec_plan_attributes(qs.plan_handle)
                     WHERE attribute = 'dbid') pa
        OUTER APPLY sys.dm_exec_text_query_plan(qs.plan_handle, qs.statement_start_offset,
                                                qs.statement_end_offset) qp
        WHERE pa.dbid > 4 AND DB_NAME(pa.dbid) <> 'AtalayaMeta'
          AND st.text NOT LIKE '%sys.dm_%'
        ORDER BY qs.total_worker_time DESC""")


# ---------------------------------------------------------------- análisis completo
def analizar_servidor(conn, excluidas=()):
    """Analiza objetos programables y caché de planes. Regresa una lista de hallazgos.

    Cada hallazgo: base_datos, objeto, tipo, texto, problemas (códigos), indices,
    tablas_viejas, mejora, ejecuciones, cpu_ms, lecturas.
    """
    bases = bases_analizables(conn, excluidas)
    hallazgos = {}

    def hallazgo(bd, objeto, tipo, texto):
        clave = (bd, objeto or texto[:200])
        if clave not in hallazgos:
            hallazgos[clave] = {"base_datos": bd, "objeto": objeto, "tipo": tipo, "texto": texto,
                                "problemas": [], "indices": [], "tablas_viejas": [],
                                "ejecuciones": 0, "cpu_ms": 0, "lecturas": 0}
        return hallazgos[clave]

    viejas_por_bd, tablas_por_bd = {}, {}
    for bd in bases:
        viejas_por_bd[bd] = estadisticas_viejas(conn, bd)
        tablas_por_bd[bd] = tablas_de_bd(conn, bd)
        for obj in objetos_programables(conn, bd):
            h = hallazgo(bd, obj["objeto"], obj["tipo"], obj["texto"] or "")
            h["problemas"] += revisar_texto(obj["texto"], es_procedimiento=obj["tipo"] == "SQL_STORED_PROCEDURE")

    for q in consultas_costosas(conn):
        bd = q["base_datos"]
        if bd not in bases:
            continue
        objeto = q["objeto"]
        h = hallazgo(bd, objeto, "Consulta ad hoc" if not objeto else None, q["texto"] or "")
        if not objeto:
            h["problemas"] += revisar_texto(q["texto"])
        probs_plan, indices = revisar_plan(q["plan_xml"])
        h["problemas"] += probs_plan
        h["indices"] += indices
        h["ejecuciones"] += int(q["ejecuciones"] or 0)
        h["cpu_ms"] += int(q["cpu_ms"] or 0)
        h["lecturas"] += int(q["lecturas"] or 0)

    resultado = []
    for h in hallazgos.values():
        viejas = [t for t in tablas_mencionadas(h["texto"], tablas_por_bd.get(h["base_datos"], []))
                  if t in viejas_por_bd.get(h["base_datos"], {})]
        if viejas:
            h["problemas"].append("ESTADISTICAS_VIEJAS")
            h["tablas_viejas"] = viejas
        h["problemas"] = sorted(set(h["problemas"]), key=list(REGLAS).index)
        if not h["problemas"]:
            continue
        # Índices repetidos (misma tabla y columnas) solo cuentan una vez
        unicos = {}
        for i in h["indices"]:
            unicos[(i["tabla"], tuple(i["igualdad"]), tuple(i["desigualdad"]), tuple(i["incluir"]))] = i
        h["indices"] = list(unicos.values())
        impacto = max((i["impacto"] for i in h["indices"]), default=0)
        h["mejora"] = estimar_mejora(h["problemas"], impacto)
        resultado.append(h)
    return sorted(resultado, key=lambda h: (-h["mejora"], h["base_datos"], h["objeto"] or ""))


def generar_carga_demo(conn):
    """Ejecuta los procedimientos 'mal escritos' de TiendaDemo para que entren a la caché de planes."""
    if not consultar(conn, "SELECT 1 AS x FROM sys.databases WHERE name = 'TiendaDemo'"):
        raise ValueError("La base TiendaDemo no existe en este servidor (ejecuta scripts/inicializar.py).")
    cur = conn.cursor()
    for sentencia in (
        "EXEC TiendaDemo.dbo.sp_VentasPorCliente @id_cliente = 15;",
        "EXEC TiendaDemo.dbo.sp_VentasDelAnio @anio = 2026;",
        "EXEC TiendaDemo.dbo.sp_BuscarCliente @texto = N'Cliente 12';",
        "SELECT * FROM TiendaDemo.dbo.ventas WHERE id_producto = 37 AND cantidad > 2;",
        "SELECT id_venta, total FROM TiendaDemo.dbo.ventas WHERE MONTH(fecha) = 11;",
    ):
        for _ in range(3):
            cur.execute(sentencia)
            while True:
                if cur.description:
                    cur.fetchall()
                if not cur.nextset():
                    break
    cur.close()
    return "Se ejecutaron 5 consultas de ejemplo en TiendaDemo (3 veces cada una). Ahora pulsa «Analizar»."
