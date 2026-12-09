"""Errores y alertas severas (Unidad 6 · Monitoreo y auditoría).

Fuente: el log de errores de SQL Server (ERRORLOG), leído con xp_readerrorlog.
Cada error aparece en dos renglones con la misma hora y el mismo proceso:

    2026-11-14 10:21:07.31  Logon   Error: 18456, Severity: 14, State: 8.
    2026-11-14 10:21:07.31  Logon   Login failed for user 'sa'. Reason: Password did not match ...

Atalaya DB une ambos renglones en un evento (origen, número de error, severidad,
fecha y mensaje) y lo guarda en AtalayaMeta.dbo.eventos_error.

Clasificación de severidad (documentación de SQL Server):
    11-16  errores que puede corregir el usuario
    17-19  errores de recursos o del motor (requieren al DBA)
    20-25  errores fatales del sistema (se cierra la conexión)
"""
import re

from app.core.conector import consultar

_RE_ERROR = re.compile(r"Error:\s*(\d+),\s*Severity:\s*(\d+),\s*State:\s*(\d+)", re.I)

NIVELES = [
    (20, "Fatal", "danger"),
    (17, "Recursos / motor", "warning"),
    (14, "Seguridad", "info"),
    (11, "Usuario", "secondary"),
    (0, "Informativo", "secondary"),
]


def nivel(severidad):
    """Regresa (nombre, color) de una severidad."""
    for minimo, nombre, color in NIVELES:
        if (severidad or 0) >= minimo:
            return nombre, color
    return "Informativo", "secondary"


def parsear_log(filas):
    """Convierte las filas de xp_readerrorlog (LogDate, ProcessInfo, Text) en eventos de error."""
    filas = sorted(filas, key=lambda f: f["LogDate"])
    eventos = []
    for i, fila in enumerate(filas):
        m = _RE_ERROR.search(fila.get("Text") or "")
        if not m:
            continue
        mensaje = ""
        for siguiente in filas[i + 1:i + 4]:      # el texto viene en el renglón siguiente del mismo proceso
            if siguiente["ProcessInfo"] != fila["ProcessInfo"]:
                continue
            if abs((siguiente["LogDate"] - fila["LogDate"]).total_seconds()) > 1:
                break
            if not _RE_ERROR.search(siguiente.get("Text") or ""):
                mensaje = siguiente["Text"].strip()
                break
        eventos.append({
            "origen": fila["ProcessInfo"], "id_error": int(m.group(1)), "severidad": int(m.group(2)),
            "estado": int(m.group(3)), "fecha_evento": fila["LogDate"],
            "mensaje": mensaje or fila["Text"].strip(),
        })
    return eventos


def leer_log(conn, desde, archivos=2):
    """Lee el log actual (0) y el anterior (1) a partir de la fecha 'desde'.

    xp_readerrorlog(archivo, 1 = log de SQL Server, texto1, texto2, desde, hasta, orden)
    """
    filas = []
    for n in range(archivos):
        try:
            filas += consultar(conn, f"""SET NOCOUNT ON;
                EXEC sys.xp_readerrorlog {int(n)}, 1, NULL, NULL, '{desde:%Y-%m-%d %H:%M:%S}', NULL, N'asc';""")
        except Exception:  # noqa: BLE001  - el archivo n puede no existir
            break
    return parsear_log(filas)


def generar_error_prueba(conn, severidad=16):
    """Escribe un error de prueba en el log de SQL Server (RAISERROR ... WITH LOG, requiere sysadmin)."""
    severidad = int(severidad)
    if severidad < 11 or severidad > 18:
        raise ValueError("La severidad de prueba debe estar entre 11 y 18.")
    cur = conn.cursor()
    try:
        cur.execute(f"RAISERROR(N'Atalaya DB: error de prueba generado desde la plataforma (severidad {severidad}).', "
                    f"{severidad}, 1) WITH LOG;")
    except Exception:  # noqa: BLE001  - RAISERROR siempre "falla": es lo esperado
        pass
    finally:
        cur.close()
