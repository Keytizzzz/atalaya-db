"""Documentación automática del esquema (módulo extra): diccionario de datos,
diagrama entidad-relación y descripciones editables (MS_Description)."""
from datetime import date

import pyodbc
from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.core.seleccion import servidor_seleccionado
from app.servicios import documentacion as doc

bp = Blueprint("documentacion", __name__, url_prefix="/documentacion")


def _bases(conn, id_servidor):
    excluidas = [f["nombre_bd"] for f in db_meta.consultar(
        "SELECT nombre_bd FROM dbo.bd_excluidas WHERE id_servidor = ?", id_servidor)]
    return doc.bases(conn, excluidas)


@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    contexto = {"servidores": servidores, "srv": srv, "bases": [], "bd": None, "doc": None, "diagrama": None,
                "error": None, "es_favorito": visitas.es_favorito(request.full_path.rstrip("?"))}
    if srv:
        try:
            conn = conectar(srv, timeout=15)
            try:
                contexto["bases"] = _bases(conn, srv["id_servidor"])
                bd = request.args.get("bd")
                bd = bd if bd in contexto["bases"] else (contexto["bases"][0] if contexto["bases"] else None)
                contexto["bd"] = bd
                if bd:
                    contexto["doc"] = doc.leer_esquema(conn, bd)
                    contexto["diagrama"] = doc.diagrama_mermaid(contexto["doc"])
            finally:
                conn.close()
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            contexto["error"] = str(e)[:400]
    if contexto["bd"]:
        visitas.registrar_visita(f"Documentación · {contexto['bd']}")
    return render_template("documentacion/esquema.html", **contexto)


@bp.route("/<int:id_servidor>/descargar")
@acceso_servidor
def descargar(id_servidor):
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor) or abort(404)
    bd = request.args.get("bd", "")
    try:
        conn = conectar(srv, timeout=15)
        try:
            if bd not in _bases(conn, id_servidor):
                abort(404)
            texto = doc.a_markdown(doc.leer_esquema(conn, bd), srv["alias"])
        finally:
            conn.close()
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
        return redirect(url_for("documentacion.principal", servidor=id_servidor, bd=bd))
    bitacora.registrar("DOCUMENTACION_DESCARGADA", f"{srv['alias']} · {bd}")
    nombre = f"diccionario_{bd}_{date.today():%Y%m%d}.md"
    return Response(texto, mimetype="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={nombre}"})


@bp.route("/<int:id_servidor>/descripcion", methods=["POST"])
@acceso_servidor
def descripcion(id_servidor):
    if not es_admin():
        abort(403)
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor) or abort(404)
    bd, esquema, tabla, columna, texto = (request.form.get(k, "") for k in ("bd", "esquema", "tabla", "columna", "texto"))
    try:
        conn = conectar(srv)
        try:
            if bd not in _bases(conn, id_servidor):
                abort(404)
            doc.guardar_descripcion(conn, bd, esquema, tabla, columna or None, texto)
        finally:
            conn.close()
        objetivo = f"{esquema}.{tabla}" + (f".{columna}" if columna else "")
        bitacora.registrar("DESCRIPCION_ESQUEMA", f"{srv['alias']} · {bd} · {objetivo}: {texto[:200]}")
        flash(f"Descripción de {objetivo} guardada.", "success")
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
    return redirect(url_for("documentacion.principal", servidor=id_servidor, bd=bd) + f"#t-{esquema}-{tabla}")
