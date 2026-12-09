"""Desempeño (Unidad 4): esperas, consultas pesadas, sesiones activas y bloqueos."""
import pyodbc
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar, construir_cadena
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.core.seguridad import descifrar
from app.core.seleccion import servidor_seleccionado
from app.servicios import desempeno as dsp

bp = Blueprint("desempeno", __name__, url_prefix="/desempeno")


def _servidor(id_servidor):
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    return srv


@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    orden = request.args.get("orden", "cpu")
    orden = orden if orden in dsp.ORDENES else "cpu"
    contexto = {"servidores": servidores, "srv": srv, "orden": orden, "error": None, "esperas": [], "consultas": [],
                "sesiones": [], "bloqueos": [], "es_favorito": visitas.es_favorito(request.full_path.rstrip("?"))}
    if srv:
        try:
            conn = conectar(srv)
            try:
                contexto["esperas"] = dsp.esperas(conn)
                contexto["consultas"] = dsp.consultas_pesadas(conn, orden)
                contexto["sesiones"] = dsp.sesiones(conn)
            finally:
                conn.close()
            contexto["bloqueos"] = dsp.arbol_bloqueos(contexto["sesiones"])
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            contexto["error"] = str(e)
    s = contexto["sesiones"]
    contexto["resumen"] = {
        "sesiones": len(s),
        "activas": sum(1 for x in s if x["estado"]),
        "bloqueadas": sum(1 for x in s if x["blocking_session_id"]),
        "transacciones": sum(1 for x in s if x["transacciones"]),
    }
    visitas.registrar_visita("Desempeño")
    return render_template("desempeno/panel.html", **contexto)


@bp.route("/<int:id_servidor>/terminar", methods=["POST"])
@acceso_servidor
def terminar(id_servidor):
    if not es_admin():
        abort(403)
    srv = _servidor(id_servidor)
    sesion = request.form.get("session_id", "0")
    try:
        conn = conectar(srv)
        try:
            mensaje = dsp.terminar_sesion(conn, sesion)
        finally:
            conn.close()
        bitacora.registrar("TERMINAR_SESION", f"{srv['alias']} · sesión {sesion}")
        flash(mensaje, "success")
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
    return redirect(url_for("desempeno.principal", servidor=id_servidor))


@bp.route("/<int:id_servidor>/bloqueo-demo", methods=["POST"])
@acceso_servidor
def bloqueo_demo(id_servidor):
    if not es_admin():
        abort(403)
    srv = _servidor(id_servidor)
    # La cadena se arma aquí (con acceso a la configuración); los hilos solo la usan para conectarse.
    cadena = construir_cadena(
        direccion=srv["direccion"], puerto=srv["puerto"], tipo_autenticacion=srv["tipo_autenticacion"],
        usuario=srv["usuario"], password=descifrar(srv["password_cifrada"]) if srv["password_cifrada"] else None,
        cifrar_conexion=bool(srv["cifrar_conexion"]), confiar_certificado=bool(srv["confiar_certificado"]))
    try:
        mensaje = dsp.generar_bloqueo_demo(lambda: pyodbc.connect(cadena, autocommit=True))
        bitacora.registrar("BLOQUEO_DEMO", srv["alias"])
        flash(mensaje + " Recarga la página para ver el head blocker.", "info")
    except (ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
    return redirect(url_for("desempeno.principal", servidor=id_servidor))
