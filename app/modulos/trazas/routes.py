"""Análisis de trazas (Unidad 6 · Monitoreo y auditoría).

Administra la sesión de Extended Events "AtalayaTrazas" en cada instancia,
importa sus eventos a AtalayaMeta.dbo.trazas y los correlaciona con los objetos
de la base de datos (tablas, vistas, procedimientos) para auditar quién hizo qué.
"""
from datetime import datetime, timedelta

import pyodbc
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.core.seleccion import servidor_seleccionado
from app.servicios import trazas_xe as xe

bp = Blueprint("trazas", __name__, url_prefix="/trazas")


def _servidor(id_servidor):
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    return srv


def importar(srv, conn):
    """Lee el ring_buffer, correlaciona con los objetos y guarda los eventos nuevos."""
    eventos = xe.leer_eventos(conn)
    ultimo = db_meta.consultar_uno("SELECT MAX(fecha_evento) AS f FROM dbo.trazas WHERE id_servidor = ?",
                                   srv["id_servidor"])
    if ultimo and ultimo["f"]:
        eventos = [e for e in eventos if e["fecha_evento"] >= ultimo["f"]]
    xe.correlacionar(eventos, xe.objetos_de(conn, [e["base_datos"] for e in eventos]))
    nuevos = 0
    for e in eventos:
        n = db_meta.ejecutar(
            """INSERT INTO dbo.trazas (id_servidor, evento, fecha_evento, base_datos, objeto, login, duracion_ms,
                                       texto_sql, aplicacion)
               SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?
               WHERE NOT EXISTS (SELECT 1 FROM dbo.trazas WHERE id_servidor = ? AND fecha_evento = ? AND evento = ?
                                 AND ISNULL(login, '') = ISNULL(?, ''))""",
            srv["id_servidor"], e["evento"], e["fecha_evento"], e["base_datos"], e["objeto"], e["login"],
            e["duracion_ms"], e["texto_sql"], e["aplicacion"],
            srv["id_servidor"], e["fecha_evento"], e["evento"], e["login"])
        nuevos += 1 if n and n > 0 else 0
    return nuevos


@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    contexto = {"servidores": servidores, "srv": srv, "estado": None, "error": None, "trazas": [], "por_objeto": [],
                "por_evento": [], "eventos": xe.EVENTOS, "f": {}, "bases": [],
                "es_favorito": visitas.es_favorito(request.full_path.rstrip("?"))}
    if not srv:
        return render_template("trazas/lista.html", **contexto)

    try:                                       # estado de la sesión e importación automática
        conn = conectar(srv, timeout=5)
        try:
            contexto["estado"] = xe.estado_sesion(conn)
            if contexto["estado"]["activa"]:
                importar(srv, conn)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001  - sin conexión, sin permisos o XML inválido: se muestra el aviso
        contexto["error"] = str(e)[:400]

    f = {k: request.args.get(k, "").strip() for k in ("evento", "bd", "objeto", "login", "q", "horas")}
    horas = int(f["horas"]) if f["horas"].isdigit() else 24
    f["horas"] = str(horas)
    condiciones = ["id_servidor = ?", "fecha_evento >= ?"]
    parametros = [srv["id_servidor"], datetime.now() - timedelta(hours=horas)]
    for campo, columna, exacto in (("evento", "evento", True), ("bd", "base_datos", True),
                                   ("objeto", "objeto", False), ("login", "login", False), ("q", "texto_sql", False)):
        if f[campo]:
            condiciones.append(f"{columna} = ?" if exacto else f"{columna} LIKE ?")
            parametros.append(f[campo] if exacto else f"%{f[campo]}%")
    donde = " AND ".join(condiciones)
    contexto["trazas"] = db_meta.consultar(
        f"SELECT TOP 500 * FROM dbo.trazas WHERE {donde} ORDER BY fecha_evento DESC", *parametros)
    contexto["por_objeto"] = db_meta.consultar(
        f"""SELECT TOP 10 objeto, COUNT(*) AS eventos, SUM(ISNULL(duracion_ms, 0)) AS duracion_ms,
                   COUNT(DISTINCT login) AS logins, MAX(fecha_evento) AS ultimo
            FROM dbo.trazas WHERE {donde} AND objeto IS NOT NULL
            GROUP BY objeto ORDER BY COUNT(*) DESC""", *parametros)
    contexto["por_evento"] = db_meta.consultar(
        f"SELECT evento, COUNT(*) AS n FROM dbo.trazas WHERE {donde} GROUP BY evento ORDER BY n DESC", *parametros)
    contexto["bases"] = [b["base_datos"] for b in db_meta.consultar(
        "SELECT DISTINCT base_datos FROM dbo.trazas WHERE id_servidor = ? AND base_datos IS NOT NULL ORDER BY base_datos",
        srv["id_servidor"])]
    contexto["f"] = f
    visitas.registrar_visita("Análisis de trazas")
    return render_template("trazas/lista.html", **contexto)


@bp.route("/<int:id_servidor>/sesion", methods=["POST"])
@acceso_servidor
def sesion(id_servidor):
    if not es_admin():
        abort(403)
    srv = _servidor(id_servidor)
    accion = request.form.get("accion")
    funciones = {"crear": xe.crear_sesion, "detener": xe.detener_sesion, "eliminar": xe.eliminar_sesion,
                 "demo": xe.generar_actividad_demo}
    if accion not in funciones:
        abort(400)
    try:
        conn = conectar(srv, timeout=10)
        try:
            if accion == "detener":        # antes de detener se guarda lo que haya en memoria
                importar(srv, conn)
            mensaje = funciones[accion](conn)
        finally:
            conn.close()
        bitacora.registrar(f"TRAZAS_{accion.upper()}", f"{srv['alias']} · {mensaje}")
        flash(mensaje + (" Los eventos aparecerán en unos 5 segundos." if accion == "demo" else ""), "success")
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
    return redirect(url_for("trazas.principal", servidor=id_servidor))
