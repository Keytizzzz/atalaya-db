"""Clasificación de datos (Unidad 6 · Seguridad): detección de columnas sensibles y
etiquetado con ADD SENSITIVITY CLASSIFICATION."""
import pyodbc
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.core.seleccion import servidor_seleccionado
from app.servicios import clasificacion as cl

bp = Blueprint("clasificacion", __name__, url_prefix="/clasificacion")


def _excluidas(id_servidor):
    return [f["nombre_bd"] for f in db_meta.consultar(
        "SELECT nombre_bd FROM dbo.bd_excluidas WHERE id_servidor = ?", id_servidor)]


def _servidor(id_servidor):
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    return srv


@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    contexto = {"servidores": servidores, "srv": srv, "bases": [], "bd": None, "existentes": [], "hallazgos": None,
                "error": None, "etiquetas": cl.ETIQUETAS, "tipos": list(cl.TIPOS), "rangos": cl.RANGOS,
                "es_favorito": visitas.es_favorito(request.full_path.rstrip("?"))}
    if srv:
        try:
            conn = conectar(srv, timeout=15)
            try:
                contexto["bases"] = cl.bases(conn, _excluidas(srv["id_servidor"]))
                bd = request.args.get("bd") or (contexto["bases"][0] if contexto["bases"] else None)
                if bd not in contexto["bases"]:
                    bd = contexto["bases"][0] if contexto["bases"] else None
                contexto["bd"] = bd
                if bd:
                    contexto["existentes"] = cl.existentes(conn, bd)
                    if request.args.get("detectar"):
                        ya = {(e["esquema"], e["tabla"], e["columna"]) for e in contexto["existentes"]}
                        contexto["hallazgos"] = [h for h in cl.detectar(conn, bd)
                                                 if (h["esquema"], h["tabla"], h["columna"]) not in ya]
            finally:
                conn.close()
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            contexto["error"] = str(e)[:400]
    por_etiqueta, por_tipo = {}, {}
    for e in contexto["existentes"]:
        por_etiqueta[e["etiqueta"] or "—"] = por_etiqueta.get(e["etiqueta"] or "—", 0) + 1
        por_tipo[e["tipo"] or "—"] = por_tipo.get(e["tipo"] or "—", 0) + 1
    contexto.update(por_etiqueta=por_etiqueta, por_tipo=por_tipo)
    if contexto["bd"]:
        visitas.registrar_visita(f"Clasificación · {contexto['bd']}")
    return render_template("clasificacion/panel.html", **contexto)


@bp.route("/<int:id_servidor>/aplicar", methods=["POST"])
@acceso_servidor
def aplicar(id_servidor):
    if not es_admin():
        abort(403)
    srv = _servidor(id_servidor)
    bd = request.form.get("bd", "")
    seleccion = request.form.getlist("seleccion")
    if not seleccion:
        flash("Marca al menos una columna para clasificar.", "warning")
        return redirect(url_for("clasificacion.principal", servidor=id_servidor, bd=bd, detectar=1))
    aplicadas, errores = [], []
    try:
        conn = conectar(srv, timeout=15)
        try:
            if bd not in cl.bases(conn, _excluidas(id_servidor)):
                abort(400)
            for clave in seleccion:
                i = clave.split("|", 1)[0]
                esquema, tabla, columna = (request.form.get(f"{campo}_{i}", "") for campo in ("esquema", "tabla", "columna"))
                try:
                    sql = cl.sentencia_clasificar(esquema, tabla, columna, request.form.get(f"etiqueta_{i}", ""),
                                                  request.form.get(f"tipo_{i}", ""), request.form.get(f"rango_{i}", ""))
                    cl.ejecutar_en_bd(conn, bd, sql)
                    aplicadas.append(f"{esquema}.{tabla}.{columna}")
                except (ValueError, pyodbc.Error) as e:
                    errores.append(f"{tabla}.{columna}: {str(e)[:150]}")
        finally:
            conn.close()
    except (ErrorConexion, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
        return redirect(url_for("clasificacion.principal", servidor=id_servidor, bd=bd))
    if aplicadas:
        bitacora.registrar("CLASIFICAR_COLUMNAS", f"{srv['alias']} · {bd} · {', '.join(aplicadas)}"[:1000])
        flash(f"Se clasificaron {len(aplicadas)} columnas en {bd}.", "success")
    if errores:
        flash("No se pudieron clasificar: " + "; ".join(errores), "danger")
    return redirect(url_for("clasificacion.principal", servidor=id_servidor, bd=bd))


@bp.route("/<int:id_servidor>/quitar", methods=["POST"])
@acceso_servidor
def quitar(id_servidor):
    if not es_admin():
        abort(403)
    srv = _servidor(id_servidor)
    bd, esquema, tabla, columna = (request.form.get(k, "") for k in ("bd", "esquema", "tabla", "columna"))
    try:
        conn = conectar(srv)
        try:
            if bd not in cl.bases(conn, _excluidas(id_servidor)):
                abort(400)
            cl.ejecutar_en_bd(conn, bd, cl.sentencia_quitar(esquema, tabla, columna))
        finally:
            conn.close()
        bitacora.registrar("QUITAR_CLASIFICACION", f"{srv['alias']} · {bd} · {esquema}.{tabla}.{columna}")
        flash(f"Se quitó la clasificación de {tabla}.{columna}.", "info")
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
    return redirect(url_for("clasificacion.principal", servidor=id_servidor, bd=bd))
