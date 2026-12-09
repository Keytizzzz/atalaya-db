"""Alertas por reglas de umbral (Unidad 6 · Monitoreo).

Después de cada muestra del recolector (cada RECOLECTOR_INTERVALO segundos) se
evalúan las reglas activas con los datos que Atalaya ya guardó:

  Métrica               De dónde sale
  --------------------  ----------------------------------------------------------
  cpu                   % de CPU de SQL Server de la última muestra (metricas_servidor)
  disco_libre_pct       disco_libre_mb / disco_total_mb de la última muestra
  health_score          servidores.health_score
  errores_severos_1h    errores de severidad >= 17 en la última hora (eventos_error)
  sin_respuesta         1 si el servidor no respondió en el último chequeo, si no 0

Ciclo de vida de una alerta (sin repetir notificaciones mientras dure):
  la condición se cumple y no había alerta   -> DISPARAR  (notificación + historial)
  se cumple y ya estaba activa               -> MANTENER  (solo actualiza el valor)
  deja de cumplirse y estaba activa          -> RESOLVER  (cierra el historial + aviso "se normalizó")
"""
from app.core import db_meta

METRICAS = {
    "cpu": ("CPU de SQL Server", "%"),
    "disco_libre_pct": ("Disco libre", "%"),
    "health_score": ("Health Score", "pts"),
    "errores_severos_1h": ("Errores severos (1 h)", ""),
    "sin_respuesta": ("Servidor sin respuesta", ""),
}
OPERADORES = {">": "mayor que", "<": "menor que"}


def cumple(valor, operador, umbral):
    if valor is None:
        return False
    return valor > float(umbral) if operador == ">" else valor < float(umbral)


def decidir(se_cumple, estaba_activa):
    if se_cumple and not estaba_activa:
        return "disparar"
    if se_cumple:
        return "mantener"
    if estaba_activa:
        return "resolver"
    return None


def describir(regla, valor):
    nombre, unidad = METRICAS.get(regla["metrica"], (regla["metrica"], ""))
    if regla["metrica"] == "sin_respuesta":
        return regla["nombre"]
    return (f"{regla['nombre']}: {nombre} = {valor:g}{unidad} "
            f"({OPERADORES.get(regla['operador'], regla['operador'])} {float(regla['umbral']):g}{unidad})")


def valores_actuales(srv):
    """Calcula las métricas del servidor con lo que ya está guardado en AtalayaMeta."""
    m = db_meta.consultar_uno(
        """SELECT TOP 1 cpu_sql, disco_total_mb, disco_libre_mb FROM dbo.metricas_servidor
           WHERE id_servidor = ? ORDER BY fecha DESC""", srv["id_servidor"]) or {}
    errores = db_meta.consultar_uno(
        """SELECT COUNT(*) AS n FROM dbo.eventos_error WHERE id_servidor = ? AND severidad >= 17
             AND fecha_evento >= DATEADD(HOUR, -1, SYSDATETIME())""", srv["id_servidor"])
    total, libre = m.get("disco_total_mb"), m.get("disco_libre_mb")
    caido = srv.get("estado_conexion") == "ERROR"
    return {
        "cpu": None if caido or m.get("cpu_sql") is None else float(m["cpu_sql"]),
        "disco_libre_pct": None if caido or not total else round(float(libre) * 100 / float(total), 1),
        "health_score": None if srv.get("health_score") is None else float(srv["health_score"]),
        "errores_severos_1h": float(errores["n"]) if errores else 0.0,
        "sin_respuesta": 1.0 if caido else 0.0,
    }


def evaluar_servidor(srv):
    """Evalúa todas las reglas activas que aplican a un servidor. Regresa cuántas se dispararon."""
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", srv["id_servidor"]) or srv
    reglas = db_meta.consultar(
        "SELECT * FROM dbo.reglas_alerta WHERE activa = 1 AND (id_servidor IS NULL OR id_servidor = ?)",
        srv["id_servidor"])
    activas = {a["id_regla"]: a for a in db_meta.consultar(
        "SELECT * FROM dbo.alertas_activas WHERE id_servidor = ?", srv["id_servidor"])}
    valores = valores_actuales(srv)
    disparadas = 0
    for r in reglas:
        valor = valores.get(r["metrica"])
        accion = decidir(cumple(valor, r["operador"], r["umbral"]), r["id_regla"] in activas)
        if accion == "disparar":
            mensaje = f"{srv['alias']}: {describir(r, valor)}"[:500]
            id_hist = db_meta.insertar(
                """INSERT INTO dbo.alertas_historial (id_regla, id_servidor, valor, mensaje)
                   OUTPUT INSERTED.id_historial VALUES (?, ?, ?, ?)""", r["id_regla"], srv["id_servidor"], valor, mensaje)
            db_meta.ejecutar("INSERT INTO dbo.alertas_activas (id_regla, id_servidor, ultimo_valor, id_historial) VALUES (?, ?, ?, ?)",
                             r["id_regla"], srv["id_servidor"], valor, id_hist)
            db_meta.ejecutar("INSERT INTO dbo.notificaciones (id_servidor, tipo, mensaje) VALUES (?, ?, ?)",
                             srv["id_servidor"], r["severidad"], "Alerta · " + mensaje)
            disparadas += 1
        elif accion == "mantener":
            db_meta.ejecutar("UPDATE dbo.alertas_activas SET ultimo_valor = ? WHERE id_regla = ? AND id_servidor = ?",
                             valor, r["id_regla"], srv["id_servidor"])
        elif accion == "resolver":
            resolver(r["id_regla"], srv["id_servidor"], f"{srv['alias']}: se normalizó «{r['nombre']}».")
    # Reglas desactivadas o borradas que tenían una alerta abierta: se cierran
    vigentes = {r["id_regla"] for r in reglas}
    for id_regla in set(activas) - vigentes:
        resolver(id_regla, srv["id_servidor"], None)
    return disparadas


def resolver(id_regla, id_servidor, aviso=None):
    a = db_meta.consultar_uno("SELECT id_historial FROM dbo.alertas_activas WHERE id_regla = ? AND id_servidor = ?",
                              id_regla, id_servidor)
    if a and a["id_historial"]:
        db_meta.ejecutar("UPDATE dbo.alertas_historial SET fecha_fin = SYSDATETIME() WHERE id_historial = ?", a["id_historial"])
    db_meta.ejecutar("DELETE FROM dbo.alertas_activas WHERE id_regla = ? AND id_servidor = ?", id_regla, id_servidor)
    if aviso:
        db_meta.ejecutar("INSERT INTO dbo.notificaciones (id_servidor, tipo, mensaje) VALUES (?, 'success', ?)",
                         id_servidor, aviso[:500])


def gancho_recolector(srv, _resultado):
    """Se registra en app.extensions['atalaya_post_muestra']: el recolector lo llama tras cada muestra."""
    evaluar_servidor(srv)
