"""Recomendaciones de buenas prácticas (Unidad 4).

Cada hallazgo trae explicación y script de corrección. Los cambios seguros
(AUTO_SHRINK, AUTO_CLOSE, PAGE_VERIFY, ...) se pueden aplicar desde aquí.
"""
import pyodbc
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.core.seleccion import servidor_seleccionado
from app.servicios import recomendaciones as rec

bp = Blueprint("recomendaciones", __name__, url_prefix="/recomendaciones")


def _excluidas(id_servidor):
    return [f["nombre_bd"] for f in db_meta.consultar(
        "SELECT nombre_bd FROM dbo.bd_excluidas WHERE id_servidor = ?", id_servidor)]


@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    lista, error = [], None
    if srv:
        try:
            conn = conectar(srv)
            try:
                lista, _ = rec.analizar(conn, _excluidas(srv["id_servidor"]))
            finally:
                conn.close()
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            error = str(e)
    severidad = request.args.get("severidad", "")
    visibles = [r for r in lista if not severidad or r["severidad"] == severidad]
    resumen = {s: sum(1 for r in lista if r["severidad"] == s) for s in rec.SEVERIDADES}
    visitas.registrar_visita("Recomendaciones")
    return render_template("recomendaciones/lista.html", servidores=servidores, srv=srv, lista=visibles, total=len(lista),
                           resumen=resumen, severidad=severidad, error=error,
                           es_favorito=visitas.es_favorito(request.full_path.rstrip("?")))


@bp.route("/<int:id_servidor>/aplicar", methods=["POST"])
@acceso_servidor
def aplicar(id_servidor):
    if not es_admin():
        abort(403)
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    codigo = request.form.get("codigo", "")
    base = request.form.get("base_datos") or None
    try:
        conn = conectar(srv, timeout=15)
        try:
            r = rec.aplicar(conn, codigo, base, _excluidas(id_servidor))
        finally:
            conn.close()
        bitacora.registrar("APLICAR_RECOMENDACION", f"{srv['alias']} · {base or 'instancia'} · {codigo} · {r['script'][:600]}")
        flash(f"Se aplicó «{r['titulo']}» en {base or srv['alias']}.", "success")
    except ValueError as e:
        flash(str(e), "warning")
    except (ErrorConexion, pyodbc.Error) as e:
        bitacora.registrar("APLICAR_RECOMENDACION_ERROR", f"{srv['alias']} · {base} · {codigo} · {e}"[:1000])
        flash(f"SQL Server rechazó el cambio: {str(e)[:300]}", "danger")
    return redirect(url_for("recomendaciones.principal", servidor=id_servidor))
