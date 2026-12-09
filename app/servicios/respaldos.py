"""Respaldo y recuperación (Unidad 5).

Todo se ejecuta con T-SQL real sobre la instancia:

  Respaldo completo     BACKUP DATABASE [bd] TO DISK = '...'
  Respaldo diferencial  BACKUP DATABASE [bd] TO DISK = '...' WITH DIFFERENTIAL
  Respaldo de log       BACKUP LOG [bd] TO DISK = '...'
  Opciones              COMPRESSION · COPY_ONLY · ENCRYPTION (AES-256 con certificado del servidor)
                        y "truncar el log": un respaldo de log normal libera (trunca) el log;
                        si no se quiere truncar se hace COPY_ONLY.
  Restauración          RESTORE DATABASE / RESTORE LOG con la cadena completa
                        (completo -> diferencial -> logs) calculada con los LSN de msdb.
  Limpieza              xp_delete_file sobre los respaldos más viejos que N días,
                        conservando siempre el último respaldo completo de cada base
                        y todo lo que depende de él.

La historia de respaldos sale de msdb.dbo.backupset / backupmediafamily, que SQL
Server llena solo; la bitácora propia (quién lo pidió, cuándo y con qué resultado)
se guarda en AtalayaMeta.dbo.operaciones_respaldo.
"""
import re
import secrets
from datetime import datetime

from app.core.conector import consultar, consultar_uno
from app.servicios.operaciones_bd import PATRON_NOMBRE, _ejecutar, _q, _s

TIPOS = {
    "COMPLETO": {"nombre": "Completo", "extension": ".bak", "msdb": "D"},
    "DIFERENCIAL": {"nombre": "Diferencial", "extension": ".dif", "msdb": "I"},
    "LOG": {"nombre": "De log", "extension": ".trn", "msdb": "L"},
}
TIPO_MSDB = {"D": "COMPLETO", "I": "DIFERENCIAL", "L": "LOG"}
CERTIFICADO = "AtalayaRespaldoCert"


class ErrorRespaldo(Exception):
    pass


# ================================================================ funciones puras (se prueban sin servidor)
def nombre_archivo(carpeta, bd, tipo, ahora=None):
    sep = "\\" if "\\" in carpeta else "/"
    if not carpeta.endswith(sep):
        carpeta += sep
    marca = (ahora or datetime.now()).strftime("%Y%m%d_%H%M%S")
    return f"{carpeta}{bd}_{tipo}_{marca}{TIPOS[tipo]['extension']}"


def validar_carpeta(carpeta):
    carpeta = (carpeta or "").strip()
    if not carpeta:
        raise ErrorRespaldo("Indica la carpeta destino.")
    if "'" in carpeta or ".." in carpeta or ";" in carpeta:
        raise ErrorRespaldo("La carpeta contiene caracteres no permitidos.")
    if not (carpeta.startswith("/") or carpeta.startswith("\\\\") or re.match(r"^[A-Za-z]:\\", carpeta)):
        raise ErrorRespaldo("Usa una ruta absoluta: /var/opt/mssql/backup, C:\\Respaldos o \\\\servidor\\carpeta.")
    return carpeta


def construir_respaldo(bd, tipo, archivo, compresion=True, truncar_log=True, copy_only=False, cifrado=False):
    """Arma la sentencia BACKUP. Regresa (sql, descripcion_de_opciones)."""
    if tipo not in TIPOS:
        raise ErrorRespaldo("Tipo de respaldo no válido.")
    if tipo == "DIFERENCIAL" and copy_only:
        raise ErrorRespaldo("Un respaldo diferencial no puede ser 'copy only' (siempre depende del último completo).")
    if tipo == "LOG" and not truncar_log:
        copy_only = True          # un respaldo de log COPY_ONLY no trunca el log

    etiqueta = "Atalaya DB · " + bd + " · " + TIPOS[tipo]["nombre"]
    opciones = ["NAME = " + _s(etiqueta), "INIT", "CHECKSUM", "STATS = 10"]
    descripcion = []
    opciones.append("COMPRESSION" if compresion else "NO_COMPRESSION")
    if compresion:
        descripcion.append("Compresión")
    if tipo == "DIFERENCIAL":
        opciones.append("DIFFERENTIAL")
    if copy_only:
        opciones.append("COPY_ONLY")
        descripcion.append("Copy only")
    if tipo == "LOG":
        descripcion.append("Trunca el log" if not copy_only else "Sin truncar el log")
    if cifrado:
        opciones.append(f"ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = {_q(CERTIFICADO)})")
        descripcion.append("Cifrado AES-256")

    instruccion = "BACKUP LOG" if tipo == "LOG" else "BACKUP DATABASE"
    sql = f"{instruccion} {_q(bd)} TO DISK = {_s(archivo)}\nWITH " + ",\n     ".join(opciones) + ";"
    return sql, ", ".join(descripcion) or "Sin opciones"


def cadena_restauracion(respaldos, id_objetivo):
    """Calcula qué respaldos hay que restaurar, en orden, para llegar al respaldo elegido.

    respaldos: filas de msdb (ver historial_msdb) de UNA base de datos.
      * Completo     -> [completo]
      * Diferencial  -> [completo base, diferencial]
      * Log          -> [completo, (diferencial más reciente de ese completo), logs consecutivos ... log elegido]
    Los logs deben formar una cadena sin huecos: cada uno empieza (first_lsn) donde
    terminó el anterior (last_lsn).
    """
    objetivo = next((r for r in respaldos if r["backup_set_id"] == id_objetivo), None)
    if not objetivo:
        raise ErrorRespaldo("El respaldo seleccionado no existe en el historial de msdb.")
    tipo = objetivo["tipo"]

    if tipo == "D":
        return [objetivo]

    if tipo == "I":
        base = next((r for r in respaldos if r["tipo"] == "D"
                     and r["backup_set_uuid"] == objetivo["differential_base_guid"]), None)
        if not base:
            raise ErrorRespaldo("No se encontró el respaldo completo en el que se basa este diferencial.")
        return [base, objetivo]

    completos = sorted((r for r in respaldos if r["tipo"] == "D" and r["last_lsn"] < objetivo["last_lsn"]),
                       key=lambda r: r["last_lsn"], reverse=True)
    for base in completos:
        cadena, punto = [base], base
        diferenciales = [r for r in respaldos if r["tipo"] == "I" and not r["is_copy_only"]
                         and r["differential_base_guid"] == base["backup_set_uuid"]
                         and r["last_lsn"] <= objetivo["last_lsn"]]
        if diferenciales:
            punto = max(diferenciales, key=lambda r: r["last_lsn"])
            cadena.append(punto)
        logs = sorted((r for r in respaldos if r["tipo"] == "L" and r["last_lsn"] > punto["last_lsn"]
                       and r["last_lsn"] <= objetivo["last_lsn"]
                       and (not r["is_copy_only"] or r is objetivo)),
                      key=lambda r: (r["first_lsn"], r["last_lsn"]))
        esperado, valida = punto["last_lsn"], True
        for log in logs:
            if log["first_lsn"] > esperado:
                valida = False
                break
            esperado = log["last_lsn"]
        if valida and logs and logs[-1] is objetivo:
            return cadena + logs
    raise ErrorRespaldo("No hay una cadena completa de respaldos (completo y logs consecutivos) "
                        "que llegue a este respaldo de log.")


def construir_restauracion(cadena, bd_destino, reemplazar=False, movimientos=None):
    """Lista de sentencias RESTORE: todas WITH NORECOVERY menos la última (WITH RECOVERY)."""
    sentencias = []
    for i, r in enumerate(cadena):
        ultima = i == len(cadena) - 1
        opciones = [f"FILE = {int(r.get('position') or 1)}"]
        if i == 0:
            for logico, fisico in (movimientos or []):
                opciones.append(f"MOVE {_s(logico)} TO {_s(fisico)}")
            if reemplazar:
                opciones.append("REPLACE")
        opciones += ["RECOVERY" if ultima else "NORECOVERY", "STATS = 10"]
        instruccion = "RESTORE LOG" if r["tipo"] == "L" else "RESTORE DATABASE"
        sentencias.append(f"{instruccion} {_q(bd_destino)} FROM DISK = {_s(r['archivo'])}\nWITH "
                          + ", ".join(opciones) + ";")
    return sentencias


def respaldos_a_limpiar(candidatos, ultimo_completo_por_bd):
    """Filtra los candidatos para no romper la cadena vigente.

    Se conserva el último respaldo completo de cada base y todo lo posterior a él.
    """
    resultado = []
    for c in candidatos:
        limite = ultimo_completo_por_bd.get(c["base_datos"])
        if limite and c["fecha_fin"] >= limite:
            continue
        resultado.append(c)
    return resultado


# ================================================================ consultas a la instancia
def bases_respaldables(conn):
    return consultar(conn, """
        SELECT name AS nombre, recovery_model_desc AS modelo, state_desc AS estado
        FROM sys.databases
        WHERE name <> 'tempdb' AND source_database_id IS NULL
        ORDER BY CASE WHEN database_id <= 4 THEN 1 ELSE 0 END, name""")


def validar(conn, bd, tipo):
    fila = consultar_uno(conn, """SELECT name, state_desc, recovery_model_desc, source_database_id
                                  FROM sys.databases WHERE name = ?""", bd)
    if not fila:
        raise ErrorRespaldo(f"La base de datos '{bd}' no existe.")
    if bd.lower() == "tempdb" or fila["source_database_id"] is not None:
        raise ErrorRespaldo("No se pueden respaldar tempdb ni los snapshots.")
    if fila["state_desc"] != "ONLINE":
        raise ErrorRespaldo(f"La base de datos está en estado {fila['state_desc']}.")
    if tipo != "COMPLETO" and bd.lower() == "master":
        raise ErrorRespaldo("La base master solo admite respaldos completos.")
    completo = consultar_uno(conn, """SELECT TOP 1 1 AS x FROM msdb.dbo.backupset
                                      WHERE database_name = ? AND type = 'D' AND is_copy_only = 0""", bd)
    if tipo == "LOG":
        if fila["recovery_model_desc"] == "SIMPLE":
            raise ErrorRespaldo("La base está en modelo de recuperación SIMPLE, que no guarda el log. "
                                "Cámbiala a Completo en el módulo Bases de datos.")
        if not completo:
            raise ErrorRespaldo("Antes del primer respaldo de log se necesita un respaldo completo.")
    if tipo == "DIFERENCIAL" and not completo:
        raise ErrorRespaldo("Un diferencial necesita un respaldo completo previo (que no sea copy only).")
    return fila


def preparar_cifrado(conn):
    """Crea (una sola vez) la llave maestra y el certificado que cifran los respaldos."""
    clave = secrets.token_urlsafe(24) + "aA1!"
    _ejecutar(conn, f"""
        IF NOT EXISTS (SELECT 1 FROM master.sys.symmetric_keys WHERE name = '##MS_DatabaseMasterKey##')
            EXEC master.sys.sp_executesql N'CREATE MASTER KEY ENCRYPTION BY PASSWORD = N''{clave}'';';
        IF NOT EXISTS (SELECT 1 FROM master.sys.certificates WHERE name = '{CERTIFICADO}')
            EXEC master.sys.sp_executesql N'CREATE CERTIFICATE {_q(CERTIFICADO)}
                 WITH SUBJECT = ''Atalaya DB - cifrado de respaldos'', EXPIRY_DATE = ''20361231'';';""")


def ejecutar_respaldo(conn, bd, tipo, archivo, compresion, truncar_log, copy_only, cifrado):
    validar(conn, bd, tipo)
    if cifrado:
        preparar_cifrado(conn)
    sql, _ = construir_respaldo(bd, tipo, archivo, compresion, truncar_log, copy_only, cifrado)
    _ejecutar(conn, sql)
    info = consultar_uno(conn, """
        SELECT TOP 1 CAST(bs.backup_size / 1048576.0 AS DECIMAL(18,2)) AS tamano_mb,
               CAST(bs.compressed_backup_size / 1048576.0 AS DECIMAL(18,2)) AS comprimido_mb
        FROM msdb.dbo.backupset bs JOIN msdb.dbo.backupmediafamily mf ON mf.media_set_id = bs.media_set_id
        WHERE mf.physical_device_name = ? ORDER BY bs.backup_finish_date DESC""", archivo) or {}
    tamano = info.get("comprimido_mb") or info.get("tamano_mb")
    return {"mensaje": f"Respaldo {TIPOS[tipo]['nombre'].lower()} de '{bd}' terminado.",
            "archivo": archivo, "tamano_mb": tamano}


def historial_msdb(conn, bd=None, dias=60):
    filtro_bd = "AND bs.database_name = ?" if bd else ""
    parametros = [-int(dias)] + ([bd] if bd else [])
    filas = consultar(conn, f"""
        SELECT bs.backup_set_id, bs.database_name AS base_datos, bs.type AS tipo, bs.position,
               bs.backup_start_date AS fecha_inicio, bs.backup_finish_date AS fecha_fin,
               CAST(bs.backup_size / 1048576.0 AS DECIMAL(18,2)) AS tamano_mb,
               CAST(bs.compressed_backup_size / 1048576.0 AS DECIMAL(18,2)) AS comprimido_mb,
               bs.first_lsn, bs.last_lsn, bs.database_backup_lsn, bs.backup_set_uuid, bs.differential_base_guid,
               bs.is_copy_only, bs.user_name AS usuario, bs.key_algorithm AS cifrado,
               mf.physical_device_name AS archivo
        FROM msdb.dbo.backupset bs
        JOIN msdb.dbo.backupmediafamily mf ON mf.media_set_id = bs.media_set_id
        WHERE bs.backup_finish_date >= DATEADD(DAY, ?, GETDATE()) {filtro_bd}
          AND mf.device_type IN (2, 102)
        ORDER BY bs.backup_finish_date DESC""", *parametros)
    for f in filas:
        f["tipo_texto"] = TIPOS[TIPO_MSDB[f["tipo"]]]["nombre"] if f["tipo"] in TIPO_MSDB else f["tipo"]
        segundos = (f["fecha_fin"] - f["fecha_inicio"]).total_seconds() if f["fecha_inicio"] else 0
        f["duracion_seg"] = round(segundos, 1)
    return filas


def archivo_existe(conn, ruta):
    fila = consultar_uno(conn, "SET NOCOUNT ON; EXEC master.dbo.xp_fileexist ?;", ruta)
    return bool(fila and list(fila.values())[0])


def archivos_logicos(conn, archivo):
    """Archivos que contiene un respaldo (RESTORE FILELISTONLY)."""
    return consultar(conn, f"RESTORE FILELISTONLY FROM DISK = {_s(archivo)};")


def operaciones_activas(conn):
    """BACKUP/RESTORE que se están ejecutando ahora mismo, con su porcentaje de avance."""
    return consultar(conn, """
        SELECT r.session_id, r.command AS comando, DB_NAME(r.database_id) AS base_datos,
               CAST(r.percent_complete AS DECIMAL(5,1)) AS avance, r.start_time AS inicio,
               CAST(r.estimated_completion_time / 60000.0 AS DECIMAL(10,1)) AS minutos_restantes
        FROM sys.dm_exec_requests r
        WHERE r.command LIKE 'BACKUP%' OR r.command LIKE 'RESTORE%'""")


def restaurar(conn, respaldos, id_objetivo, bd_destino, rutas):
    """Restaura la cadena que lleva al respaldo elegido, sobre la misma base o como una base nueva."""
    objetivo = next((r for r in respaldos if r["backup_set_id"] == id_objetivo), None)
    if not objetivo:
        raise ErrorRespaldo("El respaldo seleccionado no existe.")
    if not PATRON_NOMBRE.match(bd_destino or ""):
        raise ErrorRespaldo("El nombre destino debe iniciar con letra y usar solo letras, números, guion o guion bajo.")
    if bd_destino.lower() in {"master", "model", "msdb", "tempdb"}:
        raise ErrorRespaldo("Las bases del sistema no se restauran desde Atalaya DB.")
    cadena = cadena_restauracion(respaldos, id_objetivo)
    faltantes = [r["archivo"] for r in cadena if not archivo_existe(conn, r["archivo"])]
    if faltantes:
        raise ErrorRespaldo("Falta el archivo de respaldo: " + ", ".join(faltantes))

    misma_bd = bd_destino == objetivo["base_datos"]
    existe = consultar_uno(conn, "SELECT 1 AS x FROM sys.databases WHERE name = ?", bd_destino) is not None
    if existe and not misma_bd:
        raise ErrorRespaldo(f"Ya existe una base llamada '{bd_destino}'. Elige otro nombre.")

    movimientos = None
    if not misma_bd:               # base nueva: cada archivo lógico va a un archivo físico nuevo
        sep = rutas["separador"]
        movimientos, datos_vistos = [], 0
        for a in archivos_logicos(conn, cadena[0]["archivo"]):
            carpeta = rutas["log"] if a["Type"] == "L" else rutas["datos"]
            if a["Type"] == "L":
                extension = ".ldf"
            else:
                extension = ".mdf" if datos_vistos == 0 else ".ndf"
                datos_vistos += 1
            movimientos.append((a["LogicalName"], f"{carpeta.rstrip(sep)}{sep}{bd_destino}_{a['LogicalName']}{extension}"))

    sentencias = construir_restauracion(cadena, bd_destino, reemplazar=misma_bd, movimientos=movimientos)
    try:
        if existe:
            _ejecutar(conn, f"ALTER DATABASE {_q(bd_destino)} SET SINGLE_USER WITH ROLLBACK IMMEDIATE;")
        for sql in sentencias:
            _ejecutar(conn, sql)
    finally:
        if consultar_uno(conn, "SELECT 1 AS x FROM sys.databases WHERE name = ? AND user_access_desc = 'SINGLE_USER'",
                         bd_destino):
            try:
                _ejecutar(conn, f"ALTER DATABASE {_q(bd_destino)} SET MULTI_USER;")
            except Exception:  # noqa: BLE001
                pass
    pasos = " → ".join(TIPOS[TIPO_MSDB[r["tipo"]]]["nombre"] for r in cadena)
    return {"mensaje": f"Restauración de '{bd_destino}' terminada ({len(cadena)} archivos: {pasos}).",
            "archivo": cadena[-1]["archivo"], "tamano_mb": None, "sentencias": sentencias}


def limpiar(conn, dias, bd=None):
    """Borra los archivos de respaldo con más de 'dias' días, conservando la cadena vigente."""
    if int(dias) < 1:
        raise ErrorRespaldo("Indica al menos 1 día de antigüedad.")
    filtro_bd = "AND bs.database_name = ?" if bd else ""
    parametros = [-int(dias)] + ([bd] if bd else [])
    candidatos = consultar(conn, f"""
        SELECT bs.backup_set_id, bs.database_name AS base_datos, bs.type AS tipo,
               bs.backup_finish_date AS fecha_fin, mf.physical_device_name AS archivo
        FROM msdb.dbo.backupset bs JOIN msdb.dbo.backupmediafamily mf ON mf.media_set_id = bs.media_set_id
        WHERE bs.backup_finish_date < DATEADD(DAY, ?, GETDATE()) AND mf.device_type IN (2, 102)
          {filtro_bd}""", *parametros)
    ultimos = {f["base_datos"]: f["fecha"] for f in consultar(conn, """
        SELECT database_name AS base_datos, MAX(backup_finish_date) AS fecha
        FROM msdb.dbo.backupset WHERE type = 'D' AND is_copy_only = 0 GROUP BY database_name""")}
    eliminados, ya_no_existian, fallidos = [], [], []
    for c in respaldos_a_limpiar(candidatos, ultimos):
        ruta = c["archivo"]
        if not archivo_existe(conn, ruta):
            ya_no_existian.append(ruta)
            continue
        try:
            _ejecutar(conn, f"EXEC master.dbo.xp_delete_file 0, {_s(ruta)};")
        except Exception as e:  # noqa: BLE001
            fallidos.append(f"{ruta}: {str(e)[:150]}")
            continue
        (fallidos if archivo_existe(conn, ruta) else eliminados).append(ruta)
    mensaje = (f"Limpieza terminada: {len(eliminados)} archivos eliminados, {len(ya_no_existian)} ya no existían, "
               f"{len(fallidos)} con error. Se conservó el último respaldo completo de cada base y lo posterior.")
    return {"mensaje": mensaje, "eliminados": eliminados, "fallidos": fallidos, "ya_no_existian": ya_no_existian}


def indicadores(conn, dias=30):
    """Datos de la pestaña Insight: totales, tamaño, compresión, duración y respaldos por día."""
    filas = historial_msdb(conn, dias=dias)
    total_mb = sum(float(f["tamano_mb"] or 0) for f in filas)
    comp_mb = sum(float(f["comprimido_mb"] or f["tamano_mb"] or 0) for f in filas)
    por_dia = {}
    for f in filas:
        dia = f["fecha_fin"].strftime("%Y-%m-%d")
        por_dia.setdefault(dia, {"COMPLETO": 0, "DIFERENCIAL": 0, "LOG": 0})
        por_dia[dia][TIPO_MSDB.get(f["tipo"], "COMPLETO")] += 1
    return {
        "total": len(filas),
        "tamano_gb": round(total_mb / 1024, 2),
        "ahorro_pct": round((1 - comp_mb / total_mb) * 100, 1) if total_mb else 0,
        "duracion_prom": round(sum(f["duracion_seg"] for f in filas) / len(filas), 1) if filas else 0,
        "cifrados": sum(1 for f in filas if f["cifrado"]),
        "por_tipo": {t: sum(1 for f in filas if TIPO_MSDB.get(f["tipo"]) == t) for t in TIPOS},
        "por_dia": dict(sorted(por_dia.items())),
    }
