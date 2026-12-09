"""Análisis de trazas con Extended Events (Unidad 6 · Monitoreo y auditoría).

Atalaya DB crea en cada instancia una sesión de Extended Events llamada
"AtalayaTrazas" que guarda en memoria (ring_buffer) estos eventos de las bases
de datos de usuario:

  sql_batch_completed   lotes de T-SQL terminados (texto, duración, login)
  rpc_completed         llamadas a procedimientos desde aplicaciones
  error_reported        errores de severidad 11 o más
  object_created / object_altered / object_deleted   cambios de esquema (DDL)

Al importar, cada evento se CORRELACIONA con los objetos de la base de datos:
  * los eventos DDL y RPC ya traen el nombre del objeto;
  * para los lotes de T-SQL se buscan en el texto los nombres de las tablas,
    vistas y procedimientos que existen en esa base (sys.objects).
Así se puede responder "¿quién tocó la tabla ventas y cuándo?" (auditoría técnica).
"""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

from app.core.conector import consultar, consultar_uno

SESION = "AtalayaTrazas"
EVENTOS = {
    "sql_batch_completed": ("Lote T-SQL", "secondary"),
    "rpc_completed": ("Llamada RPC", "info"),
    "error_reported": ("Error", "danger"),
    "object_created": ("Objeto creado", "success"),
    "object_altered": ("Objeto modificado", "warning"),
    "object_deleted": ("Objeto eliminado", "danger"),
}

_ACCIONES = "ACTION(sqlserver.database_name, sqlserver.server_principal_name, sqlserver.client_app_name, sqlserver.client_hostname, sqlserver.sql_text)"
_FILTRO_BD = "[sqlserver].[database_id] > (4) AND NOT [sqlserver].[equal_i_sql_unicode_string]([sqlserver].[database_name], N'AtalayaMeta')"

SQL_CREAR = f"""
CREATE EVENT SESSION [{SESION}] ON SERVER
    ADD EVENT sqlserver.sql_batch_completed ({_ACCIONES} WHERE ({_FILTRO_BD})),
    ADD EVENT sqlserver.rpc_completed ({_ACCIONES} WHERE ({_FILTRO_BD})),
    ADD EVENT sqlserver.error_reported ({_ACCIONES} WHERE ([severity] >= (11) AND {_FILTRO_BD})),
    ADD EVENT sqlserver.object_created ({_ACCIONES} WHERE ({_FILTRO_BD})),
    ADD EVENT sqlserver.object_altered ({_ACCIONES} WHERE ({_FILTRO_BD})),
    ADD EVENT sqlserver.object_deleted ({_ACCIONES} WHERE ({_FILTRO_BD}))
    ADD TARGET package0.ring_buffer (SET max_events_limit = 5000, max_memory = 8192)
    WITH (MAX_DISPATCH_LATENCY = 5 SECONDS, STARTUP_STATE = ON, TRACK_CAUSALITY = OFF);
"""


# ================================================================ funciones puras
def parsear_ring_buffer(xml_texto, desfase_minutos=0):
    """Convierte el XML del ring_buffer en una lista de eventos (diccionarios).

    Las marcas de tiempo de Extended Events vienen en UTC; se ajustan a la hora del servidor.
    """
    if not xml_texto:
        return []
    raiz = ET.fromstring(xml_texto)
    eventos = []
    for ev in raiz.iter("event"):
        nombre = ev.get("name")
        if nombre not in EVENTOS:
            continue
        datos = {}
        for nodo in ev:
            campo = nodo.get("name")
            texto = nodo.findtext("text")
            valor = nodo.findtext("value")
            datos[campo] = texto if texto not in (None, "") else valor
        if nombre.startswith("object_") and (datos.get("ddl_phase") or "").lower() not in ("", "commit"):
            continue                    # cada DDL genera Begin y Commit: solo se guarda el Commit
        marca = ev.get("timestamp", "").replace("Z", "")[:26]
        try:
            fecha = datetime.fromisoformat(marca) + timedelta(minutes=desfase_minutos)
        except ValueError:
            continue
        duracion = datos.get("duration")
        if nombre == "error_reported":
            texto_sql = f"Error {datos.get('error_number')} (severidad {datos.get('severity')}): {datos.get('message')}"
            if datos.get("sql_text"):
                texto_sql += "\n\n" + datos["sql_text"]
        else:
            texto_sql = datos.get("batch_text") or datos.get("statement") or datos.get("sql_text") or ""
        objeto = datos.get("object_name") if nombre != "sql_batch_completed" else None
        eventos.append({
            "evento": nombre,
            "fecha_evento": fecha.replace(microsecond=(fecha.microsecond // 1000) * 1000),
            "base_datos": datos.get("database_name"),
            "objeto": objeto or None,
            "login": datos.get("server_principal_name"),
            "aplicacion": datos.get("client_app_name"),
            "duracion_ms": int(duracion) // 1000 if duracion and str(duracion).isdigit() else None,
            "texto_sql": texto_sql,
        })
    return sorted(eventos, key=lambda e: e["fecha_evento"])


def correlacionar(eventos, objetos_por_bd):
    """Para los eventos sin objeto, busca en su texto los objetos que existen en su base de datos.

    objetos_por_bd = {"TiendaDemo": ["dbo.ventas", "dbo.clientes", ...]}
    """
    for e in eventos:
        if e["objeto"] or not e["texto_sql"]:
            continue
        texto = re.sub(r"--[^\n]*|/\*.*?\*/", " ", e["texto_sql"], flags=re.S).lower()
        encontrados = []
        for completo in objetos_por_bd.get(e["base_datos"], []):
            corto = completo.split(".")[-1].lower()
            if re.search(rf"(?<![\w@#]){re.escape(corto)}(?![\w])", texto):
                encontrados.append(completo)
        e["objeto"] = ", ".join(encontrados)[:256] or None
    return eventos


# ================================================================ instancia
def estado_sesion(conn):
    fila = consultar_uno(conn, """
        SELECT (SELECT COUNT(*) FROM sys.server_event_sessions WHERE name = ?) AS existe,
               (SELECT COUNT(*) FROM sys.dm_xe_sessions WHERE name = ?) AS activa""", SESION, SESION)
    return {"existe": bool(fila["existe"]), "activa": bool(fila["activa"])}


def _ejecutar(conn, sql):
    cur = conn.cursor()
    cur.execute(sql)
    while cur.nextset():
        pass
    cur.close()


def crear_sesion(conn):
    if not estado_sesion(conn)["existe"]:
        _ejecutar(conn, SQL_CREAR)
    if not estado_sesion(conn)["activa"]:
        _ejecutar(conn, f"ALTER EVENT SESSION [{SESION}] ON SERVER STATE = START;")
    return "Sesión de trazas creada e iniciada."


def detener_sesion(conn):
    if estado_sesion(conn)["activa"]:
        _ejecutar(conn, f"ALTER EVENT SESSION [{SESION}] ON SERVER STATE = STOP;")
    return "Sesión de trazas detenida (los eventos en memoria se descartan)."


def eliminar_sesion(conn):
    if estado_sesion(conn)["existe"]:
        detener_sesion(conn)
        _ejecutar(conn, f"DROP EVENT SESSION [{SESION}] ON SERVER;")
    return "Sesión de trazas eliminada del servidor."


def leer_eventos(conn):
    fila = consultar_uno(conn, """
        SET NOCOUNT ON;
        SELECT CAST(t.target_data AS NVARCHAR(MAX)) AS xml_datos,
               DATEDIFF(MINUTE, GETUTCDATE(), GETDATE()) AS desfase
        FROM sys.dm_xe_session_targets t
        JOIN sys.dm_xe_sessions s ON s.address = t.event_session_address
        WHERE s.name = ? AND t.target_name = 'ring_buffer'""", SESION)
    if not fila:
        return []
    return parsear_ring_buffer(fila["xml_datos"], fila["desfase"] or 0)


def objetos_de(conn, bases):
    resultado = {}
    for bd in {b for b in bases if b}:
        q = "[" + bd.replace("]", "]]") + "]"
        try:
            resultado[bd] = [f["objeto"] for f in consultar(conn, f"""
                EXEC {q}.sys.sp_executesql N'SELECT s.name + ''.'' + o.name AS objeto FROM sys.objects o
                    JOIN sys.schemas s ON s.schema_id = o.schema_id
                    WHERE o.is_ms_shipped = 0 AND o.type IN (''U'', ''V'', ''P'', ''FN'', ''IF'', ''TF'', ''TR'')'""")]
        except Exception:  # noqa: BLE001  - la base pudo eliminarse
            resultado[bd] = []
    return resultado


def generar_actividad_demo(conn):
    """Genera eventos reales en TiendaDemo: consultas, un cambio de esquema y un error."""
    if not consultar_uno(conn, "SELECT 1 AS x FROM sys.databases WHERE name = 'TiendaDemo'"):
        raise ValueError("La base TiendaDemo no existe en este servidor.")
    cur = conn.cursor()
    sentencias = [
        "USE TiendaDemo;",
        "SELECT TOP 20 * FROM dbo.ventas WHERE total > 900 ORDER BY fecha DESC;",
        "EXEC dbo.sp_VentasPorCliente @id_cliente = 7;",
        "UPDATE dbo.productos SET existencia = existencia WHERE id_producto = 1;",
        "EXEC sp_executesql N'CREATE OR ALTER VIEW dbo.vw_resumen_ventas AS "
        "SELECT id_producto, SUM(total) AS total FROM dbo.ventas GROUP BY id_producto';",
        "SELECT * FROM dbo.tabla_que_no_existe;",
        "USE master;",
    ]
    for sql in sentencias:
        try:
            cur.execute(sql)
            while True:
                if cur.description:
                    cur.fetchall()
                if not cur.nextset():
                    break
        except Exception:  # noqa: BLE001  - el error de la tabla inexistente es intencional
            pass
    cur.close()
    return "Se generó actividad de ejemplo en TiendaDemo (consultas, un ALTER VIEW y un error 208)."
