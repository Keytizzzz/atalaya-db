"""Configuración de la instancia (Unidad 4).

Muestra sys.configurations comparada contra buenas prácticas y permite cambiar
una opción con sp_configure (solo Administrador; cada cambio queda en la bitácora).
"""
import pyodbc
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.core.seleccion import servidor_seleccionado
from app.servicios import configuracion_servidor as cfg

bp = Blueprint("configuracion", __name__, url_prefix="/configuracion")


@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    filas, info, error = [], {}, None
    if srv:
        try:
            conn = conectar(srv)
            try:
                filas, info = cfg.leer(conn)
            finally:
                conn.close()
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            error = str(e)
    vista = request.args.get("vista", "recomendadas")
    q = request.args.get("q", "").strip().lower()
    con_regla = [f for f in filas if f["cumple"] is not None]
    resumen = {
        "evaluadas": len(con_regla),
        "cumplen": sum(1 for f in con_regla if f["cumple"]),
        "revisar": sum(1 for f in con_regla if not f["cumple"]),
        "reinicio": sum(1 for f in filas if f["pendiente_reinicio"]),
    }
    if vista == "recomendadas":
        visibles = sorted(con_regla, key=lambda f: (f["cumple"], f["categoria"], f["nombre"]))
    else:
        visibles = filas
    if q:
        visibles = [f for f in visibles if q in f["nombre"].lower() or q in (f["descripcion"] or "").lower()]
    visitas.registrar_visita("Configuración")
    return render_template("configuracion/lista.html", servidores=servidores, srv=srv, filas=visibles, info=info,
                           error=error, resumen=resumen, vista=vista, q=q,
                           es_favorito=visitas.es_favorito(request.full_path.rstrip("?")))


@bp.route("/<int:id_servidor>/cambiar", methods=["POST"])
@acceso_servidor
def cambiar(id_servidor):
    if not es_admin():
        abort(403)
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    nombre = request.form.get("nombre", "")
    valor = request.form.get("valor", "")
    try:
        conn = conectar(srv)
        try:
            mensaje, anterior = cfg.cambiar(conn, nombre, valor)
        finally:
            conn.close()
        bitacora.registrar("CAMBIAR_CONFIGURACION", f"{srv['alias']} · {nombre}: {anterior} → {valor}")
        flash(mensaje, "success")
    except cfg.ErrorConfiguracion as e:
        flash(str(e), "danger")
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        bitacora.registrar("CAMBIAR_CONFIGURACION_ERROR", f"{srv['alias']} · {nombre} · {e}"[:1000])
        flash(f"SQL Server rechazó el cambio: {str(e)[:300]}", "danger")
    return redirect(url_for("configuracion.principal", servidor=id_servidor, vista=request.form.get("vista", "recomendadas")))
