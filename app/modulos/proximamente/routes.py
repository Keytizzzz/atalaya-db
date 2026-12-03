"""Páginas temporales de los módulos que se programarán en las siguientes entregas.

Cuando un módulo esté listo basta con crear su carpeta app/modulos/<clave>/routes.py:
la aplicación lo registra sola y esta página deja de mostrarse.
"""
from flask import Blueprint, abort, current_app, render_template

from app.core import visitas
from app.core.decoradores import login_requerido
from app.menu import DESCRIPCIONES, MENU

bp = Blueprint("proximamente", __name__, url_prefix="/modulo")


@bp.route("/<clave>")
@login_requerido
def modulo(clave):
    entrada = next((m for m in MENU if m[0] == clave), None)
    if entrada and clave in current_app.blueprints:
        abort(404)
    if not entrada:
        abort(404)
    visitas.registrar_visita(entrada[1])
    return render_template("en_desarrollo.html", clave=clave, titulo=entrada[1], icono=entrada[2],
                           unidad=entrada[3], descripcion=DESCRIPCIONES.get(clave, ""))
