"""Alertas (Unidad 6): reglas de umbral configurables que generan notificaciones.

Las reglas se evalúan solas después de cada muestra del recolector (gancho
"atalaya_post_muestra") y también con el botón «Evaluar ahora».
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from app.core import bitacora, db_meta, visitas
from app.core.decoradores import es_admin, login_requerido
from app.modulos.inicio.routes import servidores_visibles
from app.servicios import alertas as al

bp = Blueprint("alertas", __name__, url_prefix="/alertas")


@bp.record_once
def registrar_gancho(estado):
    estado.app.extensions.setdefault("atalaya_post_muestra", []).append(al.gancho_recolector)


@bp.route("/")
@login_requerido
def principal():
    servidores = servidores_visibles()
    ids = [s["id_servidor"] for s in servidores] or [0]
    marcas = ", ".join("?" for _ in ids)
    reglas = db_meta.consultar(
        f"""SELECT r.*, s.alias, u.nombre AS creador,
                   (SELECT COUNT(*) FROM dbo.alertas_activas a WHERE a.id_regla = r.id_regla AND a.id_servidor IN ({marcas})) AS disparadas
            FROM dbo.reglas_alerta r LEFT JOIN dbo.servidores s ON s.id_servidor = r.id_servidor
            LEFT JOIN dbo.usuarios u ON u.id_usuario = r.creada_por
            WHERE r.id_servidor IS NULL OR r.id_servidor IN ({marcas}) ORDER BY r.activa DESC, r.nombre""", *ids, *ids)
    activas = db_meta.consultar(
        f"""SELECT a.*, r.nombre, r.metrica, r.operador, r.umbral, r.severidad, s.alias
            FROM dbo.alertas_activas a JOIN dbo.reglas_alerta r ON r.id_regla = a.id_regla
            JOIN dbo.servidores s ON s.id_servidor = a.id_servidor
            WHERE a.id_servidor IN ({marcas}) ORDER BY CASE r.severidad WHEN 'danger' THEN 0 ELSE 1 END, a.desde""", *ids)
    historial = db_meta.consultar(
        f"""SELECT TOP 100 h.*, r.nombre, r.severidad, s.alias,
                   DATEDIFF(MINUTE, h.fecha_inicio, ISNULL(h.fecha_fin, SYSDATETIME())) AS minutos
            FROM dbo.alertas_historial h JOIN dbo.reglas_alerta r ON r.id_regla = h.id_regla
            JOIN dbo.servidores s ON s.id_servidor = h.id_servidor
            WHERE h.id_servidor IN ({marcas}) ORDER BY h.fecha_inicio DESC""", *ids)
    valores = {s["id_servidor"]: al.valores_actuales(s) for s in servidores}
    visitas.registrar_visita("Alertas")
    return render_template("alertas/panel.html", reglas=reglas, activas=activas, historial=historial,
                           servidores=servidores, valores=valores, metricas=al.METRICAS, operadores=al.OPERADORES,
                           es_favorito=visitas.es_favorito(request.full_path.rstrip("?")))


@bp.route("/evaluar", methods=["POST"])
@login_requerido
def evaluar():
    total = sum(al.evaluar_servidor(s) for s in servidores_visibles())
    bitacora.registrar("EVALUAR_ALERTAS", f"{total} alertas nuevas")
    flash(f"Reglas evaluadas: {total} alertas nuevas.", "warning" if total else "success")
    return redirect(url_for("alertas.principal"))


@bp.route("/reglas/nueva", methods=["POST"])
@login_requerido
def nueva():
    if not es_admin():
        abort(403)
    nombre = request.form.get("nombre", "").strip()[:100]
    metrica = request.form.get("metrica", "")
    operador = request.form.get("operador", "")
    severidad = request.form.get("severidad", "warning")
    id_servidor = request.form.get("id_servidor", "")
    try:
        umbral = float(request.form.get("umbral", ""))
    except ValueError:
        umbral = None
    errores = []
    if not nombre:
        errores.append("Escribe un nombre para la regla.")
    if metrica not in al.METRICAS:
        errores.append("Elige una métrica.")
    if operador not in al.OPERADORES:
        errores.append("Elige mayor que o menor que.")
    if umbral is None or umbral < 0:
        errores.append("El umbral debe ser un número positivo.")
    if severidad not in ("warning", "danger"):
        errores.append("Severidad no válida.")
    validos = {str(s["id_servidor"]) for s in servidores_visibles()}
    if id_servidor and id_servidor not in validos:
        errores.append("Servidor no válido.")
    if errores:
        flash(" ".join(errores), "danger")
        return redirect(url_for("alertas.principal"))
    db_meta.ejecutar(
        """INSERT INTO dbo.reglas_alerta (nombre, id_servidor, metrica, operador, umbral, severidad, creada_por)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        nombre, int(id_servidor) if id_servidor else None, metrica, operador, umbral, severidad, session["id_usuario"])
    bitacora.registrar("REGLA_ALERTA_CREADA", f"{nombre} · {metrica} {operador} {umbral}")
    flash(f"Regla «{nombre}» creada. Se evaluará en la siguiente muestra del recolector.", "success")
    return redirect(url_for("alertas.principal"))


@bp.route("/reglas/<int:id_regla>/alternar", methods=["POST"])
@login_requerido
def alternar(id_regla):
    if not es_admin():
        abort(403)
    r = db_meta.consultar_uno("SELECT nombre, activa FROM dbo.reglas_alerta WHERE id_regla = ?", id_regla) or abort(404)
    db_meta.ejecutar("UPDATE dbo.reglas_alerta SET activa = ? WHERE id_regla = ?", not r["activa"], id_regla)
    if r["activa"]:            # al pausarla se cierran sus alertas abiertas
        for a in db_meta.consultar("SELECT id_servidor FROM dbo.alertas_activas WHERE id_regla = ?", id_regla):
            al.resolver(id_regla, a["id_servidor"])
    bitacora.registrar("REGLA_ALERTA_" + ("PAUSADA" if r["activa"] else "ACTIVADA"), r["nombre"])
    flash(f"Regla «{r['nombre']}» {'pausada' if r['activa'] else 'activada'}.", "info")
    return redirect(url_for("alertas.principal"))


@bp.route("/reglas/<int:id_regla>/eliminar", methods=["POST"])
@login_requerido
def eliminar(id_regla):
    if not es_admin():
        abort(403)
    r = db_meta.consultar_uno("SELECT nombre FROM dbo.reglas_alerta WHERE id_regla = ?", id_regla) or abort(404)
    db_meta.ejecutar("DELETE FROM dbo.reglas_alerta WHERE id_regla = ?", id_regla)
    bitacora.registrar("REGLA_ALERTA_ELIMINADA", r["nombre"])
    flash(f"Regla «{r['nombre']}» eliminada junto con su historial.", "info")
    return redirect(url_for("alertas.principal"))
