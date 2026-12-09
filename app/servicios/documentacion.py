"""Documentación automática del esquema (módulo extra).

Lee el catálogo de una base de datos y arma su diccionario de datos:
tablas (filas, descripción), columnas (tipo, nulos, llave primaria, llave foránea,
valor por omisión, identidad, descripción), índices, llaves foráneas, vistas,
procedimientos, funciones y disparadores con su código.

Las descripciones se guardan como propiedad extendida MS_Description, el estándar
que también leen SSMS y otras herramientas. El diagrama entidad-relación se genera
en sintaxis Mermaid (erDiagram) a partir de las llaves foráneas.
"""
import re

from app.core.conector import consultar


def _q(nombre):
    return "[" + nombre.replace("]", "]]") + "]"


def _en_bd(conn, bd, sql, *params, declaracion=""):
    texto = sql.replace("'", "''")
    if params:
        return consultar(conn, f"EXEC {_q(bd)}.sys.sp_executesql N'{texto}', N'{declaracion}', " +
                         ", ".join("?" for _ in params), *params)
    return consultar(conn, f"EXEC {_q(bd)}.sys.sp_executesql N'{texto}'")


def bases(conn, excluidas=()):
    return [f["name"] for f in consultar(conn, """
        SELECT name FROM sys.databases WHERE database_id > 4 AND source_database_id IS NULL
          AND state_desc = 'ONLINE' AND name <> 'AtalayaMeta' ORDER BY name""") if f["name"] not in set(excluidas)]


def leer_esquema(conn, bd):
    tablas = _en_bd(conn, bd, """
        SELECT t.object_id, s.name AS esquema, t.name AS nombre, CAST(ep.value AS NVARCHAR(1000)) AS descripcion,
               (SELECT SUM(p.rows) FROM sys.partitions p WHERE p.object_id = t.object_id AND p.index_id IN (0, 1)) AS filas,
               t.create_date AS creada, t.modify_date AS modificada
        FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
        LEFT JOIN sys.extended_properties ep ON ep.major_id = t.object_id AND ep.minor_id = 0
             AND ep.class = 1 AND ep.name = 'MS_Description'
        WHERE t.is_ms_shipped = 0 ORDER BY s.name, t.name""")
    columnas = _en_bd(conn, bd, """
        SELECT c.object_id, c.column_id, c.name AS nombre, ty.name AS tipo, c.max_length, c.precision, c.scale,
               c.is_nullable AS nulo, c.is_identity AS identidad, dc.definition AS por_omision,
               CAST(ep.value AS NVARCHAR(1000)) AS descripcion,
               CASE WHEN EXISTS (SELECT 1 FROM sys.index_columns ic JOIN sys.indexes i
                                   ON i.object_id = ic.object_id AND i.index_id = ic.index_id
                                 WHERE i.is_primary_key = 1 AND ic.object_id = c.object_id AND ic.column_id = c.column_id)
                    THEN 1 ELSE 0 END AS pk
        FROM sys.columns c JOIN sys.tables t ON t.object_id = c.object_id
        JOIN sys.types ty ON ty.user_type_id = c.user_type_id
        LEFT JOIN sys.default_constraints dc ON dc.object_id = c.default_object_id
        LEFT JOIN sys.extended_properties ep ON ep.major_id = c.object_id AND ep.minor_id = c.column_id
             AND ep.class = 1 AND ep.name = 'MS_Description'
        WHERE t.is_ms_shipped = 0 ORDER BY c.object_id, c.column_id""")
    llaves = _en_bd(conn, bd, """
        SELECT fk.name AS nombre, fk.parent_object_id AS object_id, pc.name AS columna,
               SCHEMA_NAME(rt.schema_id) AS ref_esquema, rt.name AS ref_tabla, rc.name AS ref_columna
        FROM sys.foreign_keys fk
        JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
        JOIN sys.columns pc ON pc.object_id = fkc.parent_object_id AND pc.column_id = fkc.parent_column_id
        JOIN sys.tables rt ON rt.object_id = fkc.referenced_object_id
        JOIN sys.columns rc ON rc.object_id = fkc.referenced_object_id AND rc.column_id = fkc.referenced_column_id""")
    indices = _en_bd(conn, bd, """
        SELECT i.object_id, i.name AS nombre, i.type_desc AS tipo, i.is_unique AS unico, i.is_primary_key AS pk,
               STUFF((SELECT ', ' + c.name FROM sys.index_columns ic
                      JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
                      WHERE ic.object_id = i.object_id AND ic.index_id = i.index_id AND ic.is_included_column = 0
                      ORDER BY ic.key_ordinal FOR XML PATH('')), 1, 2, '') AS columnas
        FROM sys.indexes i JOIN sys.tables t ON t.object_id = i.object_id
        WHERE t.is_ms_shipped = 0 AND i.type > 0 ORDER BY i.object_id, i.index_id""")
    programables = _en_bd(conn, bd, """
        SELECT s.name AS esquema, o.name AS nombre, o.type_desc AS tipo, o.create_date AS creada,
               o.modify_date AS modificada, m.definition AS codigo, CAST(ep.value AS NVARCHAR(1000)) AS descripcion
        FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id
        JOIN sys.sql_modules m ON m.object_id = o.object_id
        LEFT JOIN sys.extended_properties ep ON ep.major_id = o.object_id AND ep.minor_id = 0
             AND ep.class = 1 AND ep.name = 'MS_Description'
        WHERE o.is_ms_shipped = 0 AND o.type IN ('V', 'P', 'FN', 'IF', 'TF', 'TR')
        ORDER BY o.type, s.name, o.name""")
    return armar(bd, tablas, columnas, llaves, indices, programables)


def _tipo_legible(c):
    t = c["tipo"]
    if t in ("varchar", "char", "varbinary", "binary"):
        return f"{t}({'max' if c['max_length'] == -1 else c['max_length']})"
    if t in ("nvarchar", "nchar"):
        return f"{t}({'max' if c['max_length'] == -1 else c['max_length'] // 2})"
    if t in ("decimal", "numeric"):
        return f"{t}({c['precision']},{c['scale']})"
    return t


def armar(bd, tablas, columnas, llaves, indices, programables):
    """Junta las consultas del catálogo en una estructura fácil de mostrar (función pura)."""
    por_tabla = {}
    for t in tablas:
        t.update(columnas=[], indices=[], llaves=[], completo=f"{t['esquema']}.{t['nombre']}")
        por_tabla[t["object_id"]] = t
    fk_por_col = {}
    for k in llaves:
        if k["object_id"] in por_tabla:
            por_tabla[k["object_id"]]["llaves"].append(k)
            fk_por_col[(k["object_id"], k["columna"])] = f"{k['ref_esquema']}.{k['ref_tabla']}.{k['ref_columna']}"
    for c in columnas:
        if c["object_id"] in por_tabla:
            c["tipo_legible"] = _tipo_legible(c)
            c["fk"] = fk_por_col.get((c["object_id"], c["nombre"]))
            por_tabla[c["object_id"]]["columnas"].append(c)
    for i in indices:
        if i["object_id"] in por_tabla:
            por_tabla[i["object_id"]]["indices"].append(i)
    grupos = {"VIEW": "Vistas", "SQL_STORED_PROCEDURE": "Procedimientos almacenados",
              "SQL_SCALAR_FUNCTION": "Funciones", "SQL_INLINE_TABLE_VALUED_FUNCTION": "Funciones",
              "SQL_TABLE_VALUED_FUNCTION": "Funciones", "SQL_TRIGGER": "Disparadores"}
    objetos = {}
    for p in programables:
        objetos.setdefault(grupos.get(p["tipo"], "Otros"), []).append(p)
    return {"base_datos": bd, "tablas": list(por_tabla.values()), "objetos": objetos,
            "total_columnas": sum(len(t["columnas"]) for t in por_tabla.values()),
            "documentadas": sum(1 for t in por_tabla.values() for c in t["columnas"] if c["descripcion"])}


def diagrama_mermaid(doc):
    """Diagrama entidad-relación en sintaxis Mermaid (erDiagram)."""
    def ident(texto):
        return re.sub(r"[^A-Za-z0-9_]", "_", texto)

    lineas = ["erDiagram"]
    for t in doc["tablas"]:
        lineas.append(f"    {ident(t['completo'])} {{")
        for c in t["columnas"]:
            marca = " PK" if c["pk"] else (" FK" if c["fk"] else "")
            lineas.append(f"        {ident(c['tipo'])} {ident(c['nombre'])}{marca}")
        lineas.append("    }")
    for t in doc["tablas"]:
        for k in t["llaves"]:
            lineas.append(f"    {ident(k['ref_esquema'] + '.' + k['ref_tabla'])} ||--o{{ {ident(t['completo'])} : \"{ident(k['columna'])}\"")
    return "\n".join(lineas)


def a_markdown(doc, servidor=""):
    """Diccionario de datos en Markdown (para descargar y pegar en el reporte)."""
    md = [f"# Diccionario de datos · {doc['base_datos']}", ""]
    if servidor:
        md += [f"Servidor: {servidor}", ""]
    md += [f"{len(doc['tablas'])} tablas · {doc['total_columnas']} columnas · "
           f"{doc['documentadas']} columnas con descripción", "", "## Tablas", ""]
    for t in doc["tablas"]:
        md += [f"### {t['completo']}", ""]
        if t["descripcion"]:
            md += [t["descripcion"], ""]
        md += [f"Filas: {t['filas'] or 0:,}", "", "| Columna | Tipo | Nulo | Llave | Por omisión | Descripción |",
               "|---|---|---|---|---|---|"]
        for c in t["columnas"]:
            llave = "PK" if c["pk"] else (f"FK → {c['fk']}" if c["fk"] else "")
            if c["identidad"]:
                llave = (llave + " identidad").strip()
            md.append(f"| {c['nombre']} | {c['tipo_legible']} | {'Sí' if c['nulo'] else 'No'} | {llave} | "
                      f"{(c['por_omision'] or '').replace('|', '/')} | {(c['descripcion'] or '').replace('|', '/')} |")
        if t["indices"]:
            md += ["", "Índices:", ""]
            md += [f"- {i['nombre']} ({i['tipo'].lower()}{', único' if i['unico'] else ''}): {i['columnas']}" for i in t["indices"]]
        md.append("")
    for grupo, lista in doc["objetos"].items():
        md += [f"## {grupo}", ""]
        for o in lista:
            md += [f"### {o['esquema']}.{o['nombre']}", ""]
            if o["descripcion"]:
                md += [o["descripcion"], ""]
            md += ["```sql", (o["codigo"] or "").strip(), "```", ""]
    md += ["## Diagrama entidad-relación", "", "```mermaid", diagrama_mermaid(doc), "```", ""]
    return "\n".join(md)


def guardar_descripcion(conn, bd, esquema, tabla, columna, texto):
    """Crea, actualiza o borra la propiedad MS_Description de una tabla o columna (con parámetros)."""
    texto = (texto or "").strip()[:1000]
    nivel2 = "N'COLUMN'" if columna else "NULL"
    sql = f"""
        DECLARE @existe BIT = CASE WHEN EXISTS (
            SELECT 1 FROM sys.extended_properties ep
            WHERE ep.class = 1 AND ep.name = 'MS_Description' AND ep.major_id = OBJECT_ID(QUOTENAME(@esquema) + '.' + QUOTENAME(@tabla))
              AND ep.minor_id = ISNULL(COLUMNPROPERTY(OBJECT_ID(QUOTENAME(@esquema) + '.' + QUOTENAME(@tabla)), @columna, 'ColumnId'), 0)
        ) THEN 1 ELSE 0 END;
        IF @texto = N'' AND @existe = 1
            EXEC sys.sp_dropextendedproperty N'MS_Description', N'SCHEMA', @esquema, N'TABLE', @tabla, {nivel2}, @columna;
        ELSE IF @texto <> N'' AND @existe = 1
            EXEC sys.sp_updateextendedproperty N'MS_Description', @texto, N'SCHEMA', @esquema, N'TABLE', @tabla, {nivel2}, @columna;
        ELSE IF @texto <> N''
            EXEC sys.sp_addextendedproperty N'MS_Description', @texto, N'SCHEMA', @esquema, N'TABLE', @tabla, {nivel2}, @columna;"""
    cur = conn.cursor()
    try:
        cur.execute(f"EXEC {_q(bd)}.sys.sp_executesql N'{sql.replace(chr(39), chr(39) * 2)}', "
                    "N'@esquema SYSNAME, @tabla SYSNAME, @columna SYSNAME, @texto NVARCHAR(1000)', ?, ?, ?, ?",
                    esquema, tabla, columna or None, texto)
        while cur.nextset():
            pass
    finally:
        cur.close()
