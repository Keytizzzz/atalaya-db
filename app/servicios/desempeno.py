"""Desempeño de la instancia (Unidad 4 · Operación y mantenimiento).

  Esperas principales     sys.dm_os_wait_stats (sin las esperas "de fondo" que no indican problema)
  Consultas más pesadas   sys.dm_exec_query_stats ordenadas por CPU, lecturas, duración o ejecuciones
  Sesiones activas        sys.dm_exec_sessions + sys.dm_exec_requests + texto de la sentencia
  Bloqueos                blocking_session_id: se arma el árbol y se identifica el HEAD BLOCKER
                          (la sesión que bloquea a otras pero no está bloqueada por nadie)
"""
import threading
import time

from app.core.conector import consultar

# Esperas normales del motor que no indican un problema (se excluyen del ranking)
ESPERAS_IGNORADAS = (
    "BROKER_EVENTHANDLER", "BROKER_RECEIVE_WAITFOR", "BROKER_TASK_STOP", "BROKER_TO_FLUSH", "BROKER_TRANSMITTER",
    "CHECKPOINT_QUEUE", "CLR_AUTO_EVENT", "CLR_MANUAL_EVENT", "CLR_SEMAPHORE", "DIRTY_PAGE_POLL",
    "DISPATCHER_QUEUE_SEMAPHORE", "FT_IFTS_SCHEDULER_IDLE_WAIT", "FT_IFTSHC_MUTEX", "HADR_FILESTREAM_IOMGR_IOCOMPLETION",
    "HADR_WORK_QUEUE", "LAZYWRITER_SLEEP", "LOGMGR_QUEUE", "ONDEMAND_TASK_QUEUE", "PWAIT_ALL_COMPONENTS_INITIALIZED",
    "QDS_ASYNC_QUEUE", "QDS_CLEANUP_STALE_QUERIES_TASK_MAIN_LOOP_SLEEP", "QDS_PERSIST_TASK_MAIN_LOOP_SLEEP",
    "REQUEST_FOR_DEADLOCK_SEARCH", "RESOURCE_QUEUE", "SERVER_IDLE_CHECK", "SLEEP_BPOOL_FLUSH", "SLEEP_DBSTARTUP",
    "SLEEP_DCOMSTARTUP", "SLEEP_MASTERDBREADY", "SLEEP_MASTERMDREADY", "SLEEP_MASTERUPGRADED", "SLEEP_MSDBSTARTUP",
    "SLEEP_SYSTEMTASK", "SLEEP_TASK", "SLEEP_TEMPDBSTARTUP", "SNI_HTTP_ACCEPT", "SP_SERVER_DIAGNOSTICS_SLEEP",
    "SQLTRACE_BUFFER_FLUSH", "SQLTRACE_INCREMENTAL_FLUSH_SLEEP", "WAIT_XTP_OFFLINE_CKPT_NEW_LOG", "WAITFOR",
    "XE_DISPATCHER_JOIN", "XE_DISPATCHER_WAIT", "XE_TIMER_EVENT", "XE_LIVE_TARGET_TVF", "PREEMPTIVE_XE_DISPATCHER",
    "SOS_WORK_DISPATCHER", "PARALLEL_REDO_DRAIN_WORKER", "PARALLEL_REDO_LOG_CACHE", "PARALLEL_REDO_TRAN_LIST",
    "PARALLEL_REDO_WORKER_SYNC", "PARALLEL_REDO_WORKER_WAIT_WORK", "PREEMPTIVE_OS_FLUSHFILEBUFFERS",
    "VDI_CLIENT_OTHER", "HADR_CLUSAPI_CALL", "HADR_LOGCAPTURE_WAIT", "HADR_NOTIFICATION_DEQUEUE",
    "HADR_TIMER_TASK", "MEMORY_ALLOCATION_EXT", "PREEMPTIVE_HADR_LEASE_MECHANISM", "PVS_PREALLOCATE",
)

# Prefijo de la espera -> (qué significa, qué revisar)
SIGNIFICADO_ESPERAS = [
    ("CXPACKET", "Paralelismo: hilos de una consulta esperándose entre sí.",
     "Sube 'cost threshold for parallelism' y ajusta MAXDOP en Configuración."),
    ("CXCONSUMER", "Paralelismo (consumidor), normalmente benigno.", "Revisar solo si es muy alto junto con CXPACKET."),
    ("PAGEIOLATCH", "Lectura de páginas desde disco: faltan índices o memoria.",
     "Revisa Consultas optimizadas (índices faltantes) y la memoria en Capacidad."),
    ("WRITELOG", "Escritura del log de transacciones lenta.", "Disco del log lento o transacciones muy pequeñas y frecuentes."),
    ("LCK_M", "Bloqueos: una sesión espera un recurso bloqueado por otra.", "Revisa la sección de bloqueos (head blocker)."),
    ("SOS_SCHEDULER_YIELD", "Presión de CPU: consultas que consumen mucho procesador.", "Revisa las consultas con más CPU."),
    ("ASYNC_NETWORK_IO", "El cliente tarda en recibir los resultados.", "La aplicación lee fila por fila o pide demasiadas filas."),
    ("RESOURCE_SEMAPHORE", "Consultas esperando memoria para ejecutarse.", "Consultas con ordenamientos o hash muy grandes."),
    ("PAGELATCH", "Contención en páginas en memoria (con frecuencia en tempdb).", "Agrega archivos a tempdb (Recomendaciones)."),
    ("IO_COMPLETION", "Operaciones de disco (no de páginas de datos).", "Revisa la latencia de disco en Capacidad."),
    ("THREADPOOL", "Se acabaron los hilos de trabajo.", "Muchas conexiones simultáneas o bloqueos largos."),
]


def significado(tipo):
    for prefijo, que_es, que_revisar in SIGNIFICADO_ESPERAS:
        if tipo.startswith(prefijo):
            return que_es, que_revisar
    return "Espera del motor.", ""


def arbol_bloqueos(sesiones):
    """Recibe las sesiones (session_id, blocking_session_id) y regresa los head blockers con sus bloqueadas.

    Head blocker = sesión que bloquea a alguien y que no está bloqueada por nadie.
    """
    por_id = {s["session_id"]: s for s in sesiones}
    hijos = {}
    for s in sesiones:
        b = s.get("blocking_session_id") or 0
        if b and b != s["session_id"]:
            hijos.setdefault(b, []).append(s["session_id"])

    def descendientes(sid, vistos):
        total = []
        for h in hijos.get(sid, []):
            if h in vistos:
                continue
            vistos.add(h)
            total.append(h)
            total += descendientes(h, vistos)
        return total

    cabezas = []
    for sid in hijos:
        padre = (por_id.get(sid) or {}).get("blocking_session_id") or 0
        if not padre or padre == sid:
            afectadas = descendientes(sid, {sid})
            cabezas.append({"session_id": sid, "sesion": por_id.get(sid, {"session_id": sid}),
                            "bloqueadas": afectadas, "directas": hijos[sid]})
    return sorted(cabezas, key=lambda c: -len(c["bloqueadas"]))


# ------------------------------------------------------------------ instancia
def esperas(conn, limite=10):
    lista = ", ".join(f"N'{e}'" for e in ESPERAS_IGNORADAS)
    filas = consultar(conn, f"""
        SELECT TOP ({int(limite)}) wait_type AS tipo,
               CAST(wait_time_ms / 1000.0 AS DECIMAL(18,1)) AS segundos,
               CAST(signal_wait_time_ms / 1000.0 AS DECIMAL(18,1)) AS senal_seg,
               waiting_tasks_count AS veces,
               CAST(wait_time_ms * 1.0 / NULLIF(waiting_tasks_count, 0) AS DECIMAL(18,2)) AS promedio_ms,
               CAST(100.0 * wait_time_ms / SUM(wait_time_ms) OVER () AS DECIMAL(5,1)) AS porcentaje
        FROM sys.dm_os_wait_stats
        WHERE wait_type NOT IN ({lista}) AND wait_type NOT LIKE N'SLEEP%' AND wait_time_ms > 0
        ORDER BY wait_time_ms DESC""")
    for f in filas:
        f["que_es"], f["que_revisar"] = significado(f["tipo"])
    return filas


ORDENES = {"cpu": "qs.total_worker_time", "lecturas": "qs.total_logical_reads",
           "duracion": "qs.total_elapsed_time", "ejecuciones": "qs.execution_count"}


def consultas_pesadas(conn, orden="cpu", limite=15):
    columna = ORDENES.get(orden, ORDENES["cpu"])
    return consultar(conn, f"""
        SET NOCOUNT ON;
        SELECT TOP ({int(limite)})
            DB_NAME(st.dbid) AS base_datos,
            OBJECT_NAME(st.objectid, st.dbid) AS objeto,
            SUBSTRING(st.text, (qs.statement_start_offset / 2) + 1,
                ((CASE qs.statement_end_offset WHEN -1 THEN DATALENGTH(st.text)
                  ELSE qs.statement_end_offset END - qs.statement_start_offset) / 2) + 1) AS texto,
            qs.execution_count AS ejecuciones,
            qs.total_worker_time / 1000 AS cpu_ms,
            qs.total_worker_time / 1000 / qs.execution_count AS cpu_prom_ms,
            qs.total_logical_reads AS lecturas,
            qs.total_logical_reads / qs.execution_count AS lecturas_prom,
            qs.total_elapsed_time / 1000 / qs.execution_count AS duracion_prom_ms,
            qs.last_execution_time AS ultima
        FROM sys.dm_exec_query_stats qs
        CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
        WHERE st.text NOT LIKE N'%sys.dm_exec_query_stats%'
        ORDER BY {columna} DESC""")


def sesiones(conn):
    return consultar(conn, """
        SET NOCOUNT ON;
        SELECT s.session_id, s.login_name AS login, s.host_name AS equipo, s.program_name AS programa,
               DB_NAME(COALESCE(r.database_id, s.database_id)) AS base_datos, s.status AS estado_sesion,
               r.status AS estado, r.command AS comando, r.wait_type AS espera, r.wait_time AS espera_ms,
               ISNULL(r.blocking_session_id, 0) AS blocking_session_id,
               ISNULL(r.cpu_time, s.cpu_time) AS cpu_ms, ISNULL(r.logical_reads, s.logical_reads) AS lecturas,
               DATEDIFF(SECOND, ISNULL(r.start_time, s.last_request_start_time), GETDATE()) AS segundos,
               s.open_transaction_count AS transacciones,
               t.text AS texto
        FROM sys.dm_exec_sessions s
        LEFT JOIN sys.dm_exec_requests r ON r.session_id = s.session_id
        OUTER APPLY sys.dm_exec_sql_text(COALESCE(r.sql_handle,
            (SELECT most_recent_sql_handle FROM sys.dm_exec_connections c WHERE c.session_id = s.session_id))) t
        WHERE s.is_user_process = 1 AND s.session_id <> @@SPID
        ORDER BY CASE WHEN r.session_id IS NULL THEN 1 ELSE 0 END, s.session_id""")


def terminar_sesion(conn, session_id):
    session_id = int(session_id)
    if session_id <= 50:
        raise ValueError("No se pueden terminar sesiones del sistema (1 a 50).")
    cur = conn.cursor()
    try:
        cur.execute(f"KILL {session_id};")
    finally:
        cur.close()
    return f"Se terminó la sesión {session_id}; su transacción abierta se revierte (ROLLBACK)."


def generar_bloqueo_demo(abrir_conexion, segundos=60):
    """Crea un bloqueo real en TiendaDemo para la demostración.

    Sesión A: BEGIN TRAN + UPDATE sin COMMIT (retiene el candado).
    Sesión B: intenta leer la misma fila y queda bloqueada por A.
    Después de 'segundos', A hace ROLLBACK y todo se libera.
    abrir_conexion() debe regresar una conexión nueva a la instancia.
    """
    a = abrir_conexion()
    cur = a.cursor()
    if not cur.execute("SELECT 1 FROM sys.databases WHERE name = 'TiendaDemo'").fetchone():
        a.close()
        raise ValueError("La base TiendaDemo no existe en este servidor.")
    a.autocommit = False
    cur.execute("UPDATE TiendaDemo.dbo.productos SET existencia = existencia WHERE id_producto = 1;")

    def esperar_y_liberar():
        b = None
        try:
            b = abrir_conexion()
            b.timeout = segundos + 10
            hilo_b = threading.Thread(target=lambda: _leer_bloqueada(b), daemon=True)
            hilo_b.start()
            time.sleep(segundos)
        finally:
            try:
                a.rollback()
                a.close()
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=esperar_y_liberar, daemon=True, name="atalaya-bloqueo-demo").start()
    return f"Bloqueo de ejemplo creado en TiendaDemo.dbo.productos; se libera solo en {segundos} segundos."


def _leer_bloqueada(conn):
    try:
        conn.cursor().execute("SELECT existencia FROM TiendaDemo.dbo.productos WHERE id_producto = 1;").fetchall()
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
