"""Advertencias y predicciones (Unidad 6 · extra).

Usa solo datos que Atalaya DB ya guardó (metricas_servidor y eventos_error),
así que no necesita conectarse a las instancias.
"""
from datetime import datetime, timedelta

from flask import Blueprint, render_template, request

from app.core import db_meta, visitas
from app.core.decoradores import login_requerido
from app.modulos.inicio.routes import servidores_visibles
from app.servicios import predicciones as pr


def _analizar(srv):
    id_srv = srv["id_servidor"]
    historia = db_meta.consultar(
        """SELECT fecha, ISNULL(datos_mb, 0) + ISNULL(log_mb, 0) AS total_mb, disco_libre_mb
           FROM dbo.metricas_servidor WHERE id_servidor = ? AND fecha >= DATEADD(DAY, -30, SYSDATETIME())
           ORDER BY fecha""", id_srv)
    libre = float(historia[-1]["disco_libre_mb"]) if historia and historia[-1]["disco_libre_mb"] is not None else None
    disco = pr.prediccion_disco([(h["fecha"], h["total_mb"]) for h in historia], libre)

    filas = db_meta.consultar(
        """SELECT CAST(fecha_evento AS DATE) AS dia, COUNT(*) AS n FROM dbo.eventos_error
           WHERE id_servidor = ? AND fecha_evento >= DATEADD(DAY, -14, CAST(SYSDATETIME() AS DATE))
           GROUP BY CAST(fecha_evento AS DATE)""", id_srv)
    conteos = pr.conteos_diarios(filas)
    errores = pr.prediccion_errores(conteos)

    cpu_horas = db_meta.consultar(
        """SELECT DATEADD(HOUR, DATEDIFF(HOUR, 0, fecha), 0) AS hora, AVG(CAST(cpu_sql AS FLOAT)) AS cpu
           FROM dbo.metricas_servidor WHERE id_servidor = ? AND fecha >= DATEADD(HOUR, -24, SYSDATETIME())
             AND cpu_sql IS NOT NULL
           GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, fecha), 0) ORDER BY hora""", id_srv)
    cpu = pr.prediccion_cpu([float(c["cpu"]) for c in cpu_horas])
    return {
        "srv": srv, "disco": disco, "errores": errores, "cpu": cpu,
        "advertencias": pr.advertencias(srv, disco, errores, cpu),
        "conteos": conteos, "cpu_horas": cpu_horas,
        "historia": [{"x": h["fecha"].strftime("%d/%m %H:%M"), "y": float(h["total_mb"])} for h in historia[-300:]],
    }


bp = Blueprint("predicciones", __name__, url_prefix="/predicciones")


@bp.route("/")
@login_requerido
def principal():
    servidores = servidores_visibles()
    resultados = [_analizar(s) for s in servidores]
    try:
        elegido = int(request.args.get("servidor", 0))
    except ValueError:
        elegido = 0
    detalle = next((r for r in resultados if r["srv"]["id_servidor"] == elegido), resultados[0] if resultados else None)
    hoy = datetime.now().date()
    dias = [(hoy - timedelta(days=d)).strftime("%d/%m") for d in range(13, -1, -1)]
    total_adv = sum(len(r["advertencias"]) for r in resultados)
    visitas.registrar_visita("Advertencias y predicciones")
    return render_template("predicciones/panel.html", resultados=resultados, detalle=detalle, dias=dias,
                           total_adv=total_adv, es_favorito=visitas.es_favorito(request.full_path.rstrip("?")))
