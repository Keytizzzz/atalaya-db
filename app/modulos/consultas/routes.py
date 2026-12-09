"""Consultas optimizadas (Unidad 4 · Operación y mantenimiento).

Lista los procedimientos y consultas analizados con su identificador, objeto,
base de datos, porcentaje estimado de mejora y fecha del análisis.
Las reglas están en app/servicios/analizador_consultas.py.
"""
import json
from datetime import datetime

import pyodbc
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, login_requerido
from app.core.seleccion import servidor_seleccionado
from app.servicios import analizador_consultas as analizador

bp = Blueprint("consultas", __name__, url_prefix="/consultas")


def _servidor(id_servidor):
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    return srv


@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    filas, ultimo, bases = [], None, []
    filtro_bd = request.args.get("bd", "")
    minimo = request.args.get("minimo", "0")
    minimo = int(minimo) if minimo.isdigit() else 0
    if srv:
        ultimo = db_meta.consultar_uno(
            """SELECT MAX(fecha_analisis) AS fecha, COUNT(*) AS total FROM dbo.analisis_consultas
               WHERE id_servidor = ? AND fecha_analisis = (SELECT MAX(fecha_analisis) FROM dbo.analisis_consultas
                                                           WHERE id_servidor = ?)""",
            srv["id_servidor"], srv["id_servidor"])
        if ultimo and ultimo["fecha"]:
            filas = db_meta.consultar(
                """SELECT a.id_analisis, a.base_datos, a.objeto, a.tipo_objeto, a.problemas, a.mejora_estimada,
                          a.fecha_analisis, a.ejecuciones, a.cpu_ms, a.lecturas, u.nombre AS analizado_por
                   FROM dbo.analisis_consultas a LEFT JOIN dbo.usuarios u ON u.id_usuario = a.analizado_por
                   WHERE a.id_servidor = ? AND a.fecha_analisis = ?
                   ORDER BY a.mejora_estimada DESC, a.base_datos, a.objeto""",
                srv["id_servidor"], ultimo["fecha"])
            bases = sorted({f["base_datos"] for f in filas if f["base_datos"]})
            for f in filas:
                f["codigos"] = (f["problemas"] or "").split(",") if f["problemas"] else []
            if filtro_bd:
                filas = [f for f in filas if f["base_datos"] == filtro_bd]
            filas = [f for f in filas if (f["mejora_estimada"] or 0) >= minimo]

    resumen = {
        "analizados": len(filas),
        "mejora_promedio": round(sum(f["mejora_estimada"] or 0 for f in filas) / len(filas)) if filas else 0,
        "con_indice": sum(1 for f in filas if "INDICE_FALTANTE" in f["codigos"]),
        "criticos": sum(1 for f in filas if (f["mejora_estimada"] or 0) >= 40),
    }
    conteo_reglas = {c: sum(1 for f in filas if c in f["codigos"]) for c in analizador.REGLAS}
    visitas.registrar_visita("Consultas optimizadas")
    return render_template("consultas/lista.html", servidores=servidores, srv=srv, filas=filas, ultimo=ultimo,
                           bases=bases, filtro_bd=filtro_bd, minimo=minimo, resumen=resumen,
                           reglas=analizador.REGLAS, conteo_reglas=conteo_reglas,
                           es_favorito=visitas.es_favorito(request.full_path.rstrip("?")))


@bp.route("/<int:id_servidor>/analizar", methods=["POST"])
@acceso_servidor
def analizar(id_servidor):
    srv = _servidor(id_servidor)
    excluidas = [f["nombre_bd"] for f in db_meta.consultar(
        "SELECT nombre_bd FROM dbo.bd_excluidas WHERE id_servidor = ?", id_servidor)]
    try:
        conn = conectar(srv, timeout=15)
        try:
            hallazgos = analizador.analizar_servidor(conn, excluidas)
        finally:
            conn.close()
    except (ErrorConexion, ValueError) as e:
        flash(str(e), "danger")
        return redirect(url_for("consultas.principal", servidor=id_servidor))
    except pyodbc.Error as e:
        flash(f"SQL Server rechazó el análisis: {str(e)[:300]}", "danger")
        return redirect(url_for("consultas.principal", servidor=id_servidor))

    fecha = datetime.now().replace(microsecond=0)     # todas las filas del mismo análisis comparten la fecha
    for h in hallazgos:
        db_meta.ejecutar(
            """INSERT INTO dbo.analisis_consultas
               (id_servidor, base_datos, objeto, texto_consulta, problemas, mejora_estimada, fecha_analisis,
                tipo_objeto, ejecuciones, cpu_ms, lecturas, detalle_json, analizado_por)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            id_servidor, h["base_datos"], (h["objeto"] or "Ad hoc · " + " ".join(h["texto"].split())[:90])[:256], h["texto"],
            ",".join(h["problemas"])[:1000], h["mejora"], fecha, h["tipo"], h["ejecuciones"], h["cpu_ms"],
            h["lecturas"], json.dumps({"indices": h["indices"], "tablas_viejas": h["tablas_viejas"]}),
            session["id_usuario"])
    bitacora.registrar("ANALIZAR_CONSULTAS", f"{srv['alias']} · {len(hallazgos)} objetos/consultas con hallazgos")
    if hallazgos:
        flash(f"Análisis terminado: {len(hallazgos)} objetos o consultas con oportunidades de mejora.", "success")
    else:
        flash("Análisis terminado: no se encontraron problemas. Si la caché está vacía, usa «Generar carga de ejemplo».",
              "info")
    return redirect(url_for("consultas.principal", servidor=id_servidor))


@bp.route("/<int:id_servidor>/carga-demo", methods=["POST"])
@acceso_servidor
def carga_demo(id_servidor):
    srv = _servidor(id_servidor)
    try:
        conn = conectar(srv, timeout=15)
        try:
            mensaje = analizador.generar_carga_demo(conn)
        finally:
            conn.close()
        bitacora.registrar("CARGA_DEMO_CONSULTAS", srv["alias"])
        flash(mensaje, "success")
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
    return redirect(url_for("consultas.principal", servidor=id_servidor))


@bp.route("/detalle/<int:id_analisis>")
@login_requerido
def detalle(id_analisis):
    fila = db_meta.consultar_uno(
        """SELECT a.*, s.alias, u.nombre AS analizado_por_nombre FROM dbo.analisis_consultas a
           JOIN dbo.servidores s ON s.id_servidor = a.id_servidor
           LEFT JOIN dbo.usuarios u ON u.id_usuario = a.analizado_por
           WHERE a.id_analisis = ?""", id_analisis)
    if not fila:
        abort(404)
    from app.core.decoradores import puede_ver_servidor
    if not puede_ver_servidor(fila["id_servidor"]):
        abort(403)
    detalle_json = json.loads(fila["detalle_json"] or "{}")
    indices = detalle_json.get("indices", [])
    for i in indices:
        i["script"] = analizador.script_indice(i)
    codigos = [c for c in (fila["problemas"] or "").split(",") if c]
    historial = db_meta.consultar(
        """SELECT TOP 10 id_analisis, mejora_estimada, fecha_analisis FROM dbo.analisis_consultas
           WHERE id_servidor = ? AND base_datos = ? AND objeto = ? ORDER BY fecha_analisis DESC""",
        fila["id_servidor"], fila["base_datos"], fila["objeto"])
    visitas.registrar_visita(f"Consulta · {fila['objeto']}")
    return render_template("consultas/detalle.html", fila=fila, codigos=codigos, reglas=analizador.REGLAS,
                           indices=indices, tablas_viejas=detalle_json.get("tablas_viejas", []),
                           historial=historial, es_favorito=visitas.es_favorito(request.path))
