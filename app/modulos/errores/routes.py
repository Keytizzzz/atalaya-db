"""Errores y alertas severas (Unidad 6 · Monitoreo y auditoría).

Lista, por instancia, el origen del evento, el número de error, la severidad,
la fecha/hora y el mensaje, con búsqueda y filtros. Los eventos se copian del
log de SQL Server a AtalayaMeta.dbo.eventos_error cada vez que se sincroniza.
"""
from datetime import datetime, timedelta

import pyodbc
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.modulos.inicio.routes import servidores_visibles
from app.servicios import monitoreo_errores as me

bp = Blueprint("errores", __name__, url_prefix="/errores")


def sincronizar(srv):
    """Copia los errores nuevos del log de SQL Server. Regresa el número de eventos nuevos."""
    ultimo = db_meta.consultar_uno("SELECT MAX(fecha_evento) AS f FROM dbo.eventos_error WHERE id_servidor = ?",
                                   srv["id_servidor"])
    desde = ultimo["f"] if ultimo and ultimo["f"] else datetime.now() - timedelta(days=7)
    conn = conectar(srv, timeout=5)
    try:
        eventos = me.leer_log(conn, desde)
    finally:
        conn.close()
    nuevos = 0
    for e in eventos:
        insertados = db_meta.ejecutar(
            """INSERT INTO dbo.eventos_error (id_servidor, origen, id_error, severidad, fecha_evento, mensaje)
               SELECT ?, ?, ?, ?, ?, ?
               WHERE NOT EXISTS (SELECT 1 FROM dbo.eventos_error WHERE id_servidor = ? AND fecha_evento = ?
                                 AND id_error = ? AND origen = ?)""",
            srv["id_servidor"], e["origen"], e["id_error"], e["severidad"], e["fecha_evento"], e["mensaje"][:4000],
            srv["id_servidor"], e["fecha_evento"], e["id_error"], e["origen"])
        if insertados and insertados > 0:
            nuevos += 1
            if e["severidad"] >= 17:      # alerta severa: aparece en la campana de notificaciones
                db_meta.ejecutar(
                    "INSERT INTO dbo.notificaciones (id_servidor, tipo, mensaje) VALUES (?, 'danger', ?)",
                    srv["id_servidor"],
                    f"{srv['alias']}: error {e['id_error']} de severidad {e['severidad']}. {e['mensaje']}"[:500])
    return nuevos


@bp.route("/")
@login_requerido
def principal():
    servidores = servidores_visibles()
    ids_visibles = [s["id_servidor"] for s in servidores]
    try:
        elegido = int(request.args.get("servidor", 0))
    except ValueError:
        elegido = 0
    srv = next((s for s in servidores if s["id_servidor"] == elegido), None)

    aviso = None
    if srv:                              # al abrir una instancia se sincroniza su log
        try:
            sincronizar(srv)
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            aviso = f"No se pudo leer el log de {srv['alias']}: {e}"

    f = {k: request.args.get(k, "").strip() for k in ("q", "severidad", "id_error", "origen", "desde", "hasta")}
    condiciones, parametros = [], []
    ids = [srv["id_servidor"]] if srv else ids_visibles
    if ids:
        condiciones.append(f"e.id_servidor IN ({', '.join('?' for _ in ids)})")
        parametros += ids
    else:
        condiciones.append("1 = 0")
    if f["q"]:
        condiciones.append("e.mensaje LIKE ?")
        parametros.append(f"%{f['q']}%")
    if f["severidad"].isdigit():
        condiciones.append("e.severidad >= ?")
        parametros.append(int(f["severidad"]))
    if f["id_error"].isdigit():
        condiciones.append("e.id_error = ?")
        parametros.append(int(f["id_error"]))
    if f["origen"]:
        condiciones.append("e.origen LIKE ?")
        parametros.append(f"%{f['origen']}%")
    for campo, operador, extra in (("desde", ">=", 0), ("hasta", "<", 1)):
        try:
            fecha = datetime.strptime(f[campo], "%Y-%m-%d") + timedelta(days=extra)
            condiciones.append(f"e.fecha_evento {operador} ?")
            parametros.append(fecha)
        except ValueError:
            pass
    donde = " AND ".join(condiciones)
    eventos = db_meta.consultar(
        f"""SELECT TOP 500 e.*, s.alias FROM dbo.eventos_error e JOIN dbo.servidores s ON s.id_servidor = e.id_servidor
            WHERE {donde} ORDER BY e.fecha_evento DESC""", *parametros)
    for e in eventos:
        e["nivel"], e["color"] = me.nivel(e["severidad"])

    # Indicadores y gráfica de las últimas 24 horas (sin filtros de texto, solo por instancia)
    filtro_ids = f"id_servidor IN ({', '.join('?' for _ in ids)})" if ids else "1 = 0"
    resumen = db_meta.consultar_uno(
        f"""SELECT COUNT(*) AS total,
                   SUM(CASE WHEN severidad >= 17 THEN 1 ELSE 0 END) AS severos,
                   SUM(CASE WHEN id_error = 18456 THEN 1 ELSE 0 END) AS logins_fallidos
            FROM dbo.eventos_error WHERE {filtro_ids} AND fecha_evento >= DATEADD(HOUR, -24, SYSDATETIME())""", *ids)
    frecuente = db_meta.consultar_uno(
        f"""SELECT TOP 1 id_error, COUNT(*) AS n FROM dbo.eventos_error
            WHERE {filtro_ids} AND fecha_evento >= DATEADD(DAY, -7, SYSDATETIME())
            GROUP BY id_error ORDER BY COUNT(*) DESC""", *ids)
    por_hora = db_meta.consultar(
        f"""SELECT DATEADD(HOUR, DATEDIFF(HOUR, 0, fecha_evento), 0) AS hora,
                   SUM(CASE WHEN severidad >= 17 THEN 1 ELSE 0 END) AS severos,
                   SUM(CASE WHEN severidad < 17 THEN 1 ELSE 0 END) AS otros
            FROM dbo.eventos_error WHERE {filtro_ids} AND fecha_evento >= DATEADD(HOUR, -24, SYSDATETIME())
            GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, fecha_evento), 0) ORDER BY hora""", *ids)
    ahora = datetime.now().replace(minute=0, second=0, microsecond=0)
    horas = [ahora - timedelta(hours=h) for h in range(23, -1, -1)]
    mapa = {p["hora"]: p for p in por_hora}
    grafica = {"etiquetas": [h.strftime("%H:00") for h in horas],
               "severos": [int((mapa.get(h) or {}).get("severos") or 0) for h in horas],
               "otros": [int((mapa.get(h) or {}).get("otros") or 0) for h in horas]}

    visitas.registrar_visita("Errores severos")
    return render_template("errores_severos/lista.html", servidores=servidores, srv=srv, eventos=eventos, f=f,
                           resumen=resumen or {}, frecuente=frecuente, grafica=grafica, aviso=aviso,
                           niveles=me.NIVELES, es_favorito=visitas.es_favorito(request.full_path.rstrip("?")))


@bp.route("/sincronizar", methods=["POST"])
@login_requerido
def sincronizar_todo():
    total, fallas = 0, []
    for srv in servidores_visibles():
        if not srv["monitoreo_activo"]:
            continue
        try:
            total += sincronizar(srv)
        except (ErrorConexion, ValueError, pyodbc.Error):
            fallas.append(srv["alias"])
    bitacora.registrar("SINCRONIZAR_ERRORES", f"{total} eventos nuevos")
    flash(f"Se sincronizó el log de errores: {total} eventos nuevos."
          + (f" Sin respuesta: {', '.join(fallas)}." if fallas else ""), "warning" if fallas else "success")
    return redirect(url_for("errores.principal", servidor=request.form.get("servidor", 0)))


@bp.route("/<int:id_servidor>/prueba", methods=["POST"])
@acceso_servidor
def prueba(id_servidor):
    if not es_admin():
        abort(403)
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    try:
        conn = conectar(srv)
        try:
            me.generar_error_prueba(conn, request.form.get("severidad", "16"))
        finally:
            conn.close()
        nuevos = sincronizar(srv)
        bitacora.registrar("ERROR_DE_PRUEBA", f"{srv['alias']} · severidad {request.form.get('severidad', '16')}")
        flash(f"Se escribió un error de prueba en el log de {srv['alias']} ({nuevos} eventos nuevos).", "success")
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
    return redirect(url_for("errores.principal", servidor=id_servidor))
