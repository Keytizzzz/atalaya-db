"""Recomendaciones de buenas prácticas (Unidad 4 · Operación y mantenimiento).

Chequeos propios del equipo. Cada uno explica el problema y genera el script de
corrección. Los marcados como "aplicable" se pueden ejecutar desde Atalaya DB
(son cambios seguros y reversibles); los demás solo muestran el script.

  Código                  Severidad  Qué revisa
  ----------------------  ---------  ----------------------------------------------------
  SIN_RESPALDO            alta       base sin respaldo completo en 7 días (o nunca)
  LOG_SIN_RESPALDO        alta       modelo Completo sin respaldo de log en 24 h (el log crece sin límite)
  PAGE_VERIFY             alta       PAGE_VERIFY distinto de CHECKSUM (no detecta páginas dañadas)
  AUTO_SHRINK             media      AUTO_SHRINK activado (fragmenta y consume CPU)
  AUTO_CLOSE              media      AUTO_CLOSE activado (la base se cierra y reabre en cada conexión)
  ESTADISTICAS_AUTO       media      AUTO_UPDATE_STATISTICS desactivado
  CRECIMIENTO_PORCENTAJE  media      archivos que crecen en %, cada vez más grande y lento
  MUCHOS_VLF              media      más de 300 archivos virtuales de log (recuperación lenta)
  COMPATIBILIDAD          baja       nivel de compatibilidad menor al del motor
  PROPIETARIO             baja       propietario de la base distinto de sa (o huérfano)
  TEMPDB_ARCHIVOS         media      tempdb con menos archivos de datos que min(núcleos, 8)
  MEMORIA_SIN_LIMITE      alta       max server memory sin configurar
"""
from datetime import datetime, timedelta

from app.core.conector import consultar, consultar_uno

SEVERIDADES = {"alta": ("danger", 0), "media": ("warning", 1), "baja": ("info", 2)}


def _q(nombre):
    return "[" + nombre.replace("]", "]]") + "]"


def _s(texto):
    return "N'" + texto.replace("'", "''") + "'"


CHEQUEOS = {
    "SIN_RESPALDO": ("alta", "Sin respaldo completo reciente", False,
                     "Si el disco falla o alguien borra datos, no hay de dónde recuperarlos.",
                     lambda d: f"BACKUP DATABASE {_q(d['nombre'])} TO DISK = N'{d['ruta_respaldo']}{d['nombre']}_COMPLETO.bak'\n"
                               "WITH COMPRESSION, CHECKSUM, STATS = 10;"),
    "LOG_SIN_RESPALDO": ("alta", "Modelo Completo sin respaldos de log", False,
                         "En modelo Completo el log solo se libera al respaldarlo; si no se respalda crece hasta llenar el disco.",
                         lambda d: f"BACKUP LOG {_q(d['nombre'])} TO DISK = N'{d['ruta_respaldo']}{d['nombre']}_LOG.trn'\n"
                                   "WITH COMPRESSION, CHECKSUM;\n-- o, si no se necesita recuperar a un punto en el tiempo:\n"
                                   f"-- ALTER DATABASE {_q(d['nombre'])} SET RECOVERY SIMPLE;"),
    "PAGE_VERIFY": ("alta", "Verificación de páginas sin CHECKSUM", True,
                    "Sin CHECKSUM, SQL Server no detecta páginas dañadas en disco hasta que es tarde.",
                    lambda d: f"ALTER DATABASE {_q(d['nombre'])} SET PAGE_VERIFY CHECKSUM WITH NO_WAIT;"),
    "AUTO_SHRINK": ("media", "AUTO_SHRINK activado", True,
                    "Encoger y volver a crecer los archivos fragmenta los índices y consume CPU y disco.",
                    lambda d: f"ALTER DATABASE {_q(d['nombre'])} SET AUTO_SHRINK OFF WITH NO_WAIT;"),
    "AUTO_CLOSE": ("media", "AUTO_CLOSE activado", True,
                   "La base se cierra al desconectarse el último usuario y tarda en reabrirse; vacía su caché.",
                   lambda d: f"ALTER DATABASE {_q(d['nombre'])} SET AUTO_CLOSE OFF WITH NO_WAIT;"),
    "ESTADISTICAS_AUTO": ("media", "Actualización automática de estadísticas desactivada", True,
                          "Con estadísticas viejas el optimizador estima mal y elige planes lentos.",
                          lambda d: f"ALTER DATABASE {_q(d['nombre'])} SET AUTO_UPDATE_STATISTICS ON WITH NO_WAIT;"),
    "CRECIMIENTO_PORCENTAJE": ("media", "Archivos que crecen en porcentaje", True,
                               "Un crecimiento del 10 % es cada vez más grande; los crecimientos grandes congelan la base mientras ocurren.",
                               lambda d: "\n".join(f"ALTER DATABASE {_q(d['nombre'])} MODIFY FILE (NAME = {_s(a)}, FILEGROWTH = 256MB);"
                                                   for a in d.get("archivos_porcentaje", []))),
    "MUCHOS_VLF": ("media", "Demasiados archivos virtuales de log (VLF)", False,
                   "Muchos crecimientos pequeños del log hacen lentos el arranque, la restauración y la replicación.",
                   lambda d: f"USE {_q(d['nombre'])};\n-- 1) respalda el log  2) encógelo  3) hazlo crecer en un solo paso\n"
                             f"DBCC SHRINKFILE ({_s(d.get('log_logico', ''))}, 1);\n"
                             f"ALTER DATABASE {_q(d['nombre'])} MODIFY FILE (NAME = {_s(d.get('log_logico', ''))}, SIZE = 1024MB, FILEGROWTH = 512MB);"),
    "COMPATIBILIDAD": ("baja", "Nivel de compatibilidad antiguo", False,
                       "La base no aprovecha las mejoras del optimizador de la versión instalada. Pruébalo antes en desarrollo.",
                       lambda d: f"ALTER DATABASE {_q(d['nombre'])} SET COMPATIBILITY_LEVEL = {d['compatibilidad_motor']};"),
    "PROPIETARIO": ("baja", "Propietario distinto de sa", True,
                    "Si el login propietario se elimina o deshabilita, algunas operaciones fallan (base huérfana).",
                    lambda d: f"ALTER AUTHORIZATION ON DATABASE::{_q(d['nombre'])} TO [sa];"),
    "TEMPDB_ARCHIVOS": ("media", "tempdb con pocos archivos de datos", False,
                        "Con un solo archivo las sesiones compiten por las mismas páginas de asignación (contención PAGELATCH).",
                        lambda d: "\n".join(
                            f"ALTER DATABASE [tempdb] ADD FILE (NAME = N'tempdev{n}', FILENAME = N'{d['ruta_datos']}tempdb{n}.ndf', "
                            "SIZE = 64MB, FILEGROWTH = 64MB);" for n in range(d["archivos_tempdb"] + 1, d["archivos_tempdb_ideal"] + 1))),
    "MEMORIA_SIN_LIMITE": ("alta", "Memoria máxima sin configurar", False,
                           "SQL Server puede tomar toda la RAM y dejar al sistema operativo sin memoria. Ajústala en el módulo Configuración.",
                           lambda d: "EXEC sp_configure 'show advanced options', 1; RECONFIGURE;\n"
                                     f"EXEC sp_configure 'max server memory (MB)', {d['memoria_recomendada']}; RECONFIGURE;"),
}


# ================================================================ reglas puras
def revisar_base(d, ahora=None):
    """d = datos de una base (ver datos_bases). Regresa la lista de códigos que aplican."""
    ahora = ahora or datetime.now()
    codigos = []
    if not d.get("ultimo_completo") or d["ultimo_completo"] < ahora - timedelta(days=7):
        codigos.append("SIN_RESPALDO")
    if d["modelo"] == "FULL" and d.get("ultimo_completo") and \
            (not d.get("ultimo_log") or d["ultimo_log"] < ahora - timedelta(hours=24)):
        codigos.append("LOG_SIN_RESPALDO")
    if d["page_verify"] != "CHECKSUM":
        codigos.append("PAGE_VERIFY")
    if d["auto_shrink"]:
        codigos.append("AUTO_SHRINK")
    if d["auto_close"]:
        codigos.append("AUTO_CLOSE")
    if not d["auto_update_stats"]:
        codigos.append("ESTADISTICAS_AUTO")
    if d.get("archivos_porcentaje"):
        codigos.append("CRECIMIENTO_PORCENTAJE")
    if (d.get("vlf") or 0) > 300:
        codigos.append("MUCHOS_VLF")
    if d["compatibilidad"] < d["compatibilidad_motor"]:
        codigos.append("COMPATIBILIDAD")
    if d.get("propietario") != "sa":
        codigos.append("PROPIETARIO")
    return codigos


def revisar_instancia(i):
    codigos = []
    if i["archivos_tempdb"] < i["archivos_tempdb_ideal"]:
        codigos.append("TEMPDB_ARCHIVOS")
    if i["max_memoria"] == 2147483647:
        codigos.append("MEMORIA_SIN_LIMITE")
    return codigos


def armar(codigo, datos, base_datos=None):
    severidad, titulo, aplicable, explicacion, script = CHEQUEOS[codigo]
    color, orden = SEVERIDADES[severidad]
    return {"codigo": codigo, "base_datos": base_datos, "severidad": severidad, "color": color, "orden": orden,
            "titulo": titulo, "explicacion": explicacion, "script": script(datos), "aplicable": aplicable}


# ================================================================ instancia
def datos_instancia(conn):
    i = consultar_uno(conn, """
        SET NOCOUNT ON;
        SELECT si.cpu_count AS nucleos, si.physical_memory_kb / 1024 AS memoria_total_mb,
               (SELECT COUNT(*) FROM tempdb.sys.database_files WHERE type = 0) AS archivos_tempdb,
               (SELECT CAST(value AS BIGINT) FROM sys.configurations WHERE name = 'max server memory (MB)') AS max_memoria,
               CAST(SERVERPROPERTY('ProductMajorVersion') AS INT) * 10 AS compatibilidad_motor,
               CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS NVARCHAR(400)) AS ruta_datos,
               CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS NVARCHAR(400)) AS ruta_respaldo
        FROM sys.dm_os_sys_info si""")
    sep = "\\" if "\\" in (i["ruta_datos"] or "") else "/"
    for k in ("ruta_datos", "ruta_respaldo"):
        if i[k] and not i[k].endswith(sep):
            i[k] += sep
    i["archivos_tempdb_ideal"] = min(8, int(i["nucleos"] or 1))
    total = int(i["memoria_total_mb"] or 0)
    i["memoria_recomendada"] = max(512, int(total - max(1024, total * 0.15)))
    return i


def datos_bases(conn, inst, excluidas=()):
    bases = consultar(conn, """
        SELECT d.name AS nombre, d.recovery_model_desc AS modelo, d.page_verify_option_desc AS page_verify,
               d.is_auto_shrink_on AS auto_shrink, d.is_auto_close_on AS auto_close,
               d.is_auto_update_stats_on AS auto_update_stats, d.compatibility_level AS compatibilidad,
               SUSER_SNAME(d.owner_sid) AS propietario,
               (SELECT MAX(backup_finish_date) FROM msdb.dbo.backupset b WHERE b.database_name = d.name AND b.type = 'D') AS ultimo_completo,
               (SELECT MAX(backup_finish_date) FROM msdb.dbo.backupset b WHERE b.database_name = d.name AND b.type = 'L') AS ultimo_log,
               (SELECT COUNT(*) FROM sys.dm_db_log_info(d.database_id)) AS vlf
        FROM sys.databases d
        WHERE d.database_id > 4 AND d.source_database_id IS NULL AND d.state_desc = 'ONLINE'
        ORDER BY d.name""")
    archivos = consultar(conn, """SELECT DB_NAME(database_id) AS bd, name AS logico, type_desc AS tipo, is_percent_growth
                                  FROM sys.master_files WHERE database_id > 4""")
    resultado = []
    for b in bases:
        if b["nombre"] in set(excluidas):
            continue
        propios = [a for a in archivos if a["bd"] == b["nombre"]]
        b["archivos_porcentaje"] = [a["logico"] for a in propios if a["is_percent_growth"]]
        b["log_logico"] = next((a["logico"] for a in propios if a["tipo"] == "LOG"), "")
        b.update(compatibilidad_motor=inst["compatibilidad_motor"], ruta_respaldo=inst["ruta_respaldo"])
        resultado.append(b)
    return resultado


def analizar(conn, excluidas=()):
    inst = datos_instancia(conn)
    lista = [armar(c, inst) for c in revisar_instancia(inst)]
    for b in datos_bases(conn, inst, excluidas):
        lista += [armar(c, b, b["nombre"]) for c in revisar_base(b)]
    return sorted(lista, key=lambda r: (r["orden"], r["base_datos"] or "", r["codigo"])), inst


def aplicar(conn, codigo, base_datos, excluidas=()):
    """Vuelve a analizar en el servidor y ejecuta el script de ESA recomendación.

    El script nunca viene del navegador: se genera aquí, así nadie puede mandar T-SQL arbitrario.
    """
    if codigo not in CHEQUEOS or not CHEQUEOS[codigo][2]:
        raise ValueError("Esta recomendación no se aplica automáticamente; copia el script y revísalo.")
    lista, _ = analizar(conn, excluidas)
    rec = next((r for r in lista if r["codigo"] == codigo and r["base_datos"] == base_datos), None)
    if not rec:
        raise ValueError("La recomendación ya no aplica (quizá ya se corrigió).")
    cur = conn.cursor()
    try:
        cur.execute(rec["script"])
        while cur.nextset():
            pass
    finally:
        cur.close()
    return rec
