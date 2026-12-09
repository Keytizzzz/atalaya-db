"""Control de acceso de la plataforma (Unidad 6 · Seguridad).

Reglas del equipo para las cuentas de usuario de Atalaya DB (no del motor):

  * Las contraseñas solo se guardan como hash bcrypt (app/core/seguridad.py).
  * Al restablecer una contraseña se genera una temporal aleatoria de 12 caracteres
    que cumple la política (mayúscula, minúscula, número y símbolo); se muestra una
    sola vez al administrador.
  * Estado de la cuenta (en este orden de prioridad):
      Deshabilitada  activo = 0
      Expirada       fecha_expiracion < hoy
      Bloqueada      bloqueado_hasta > ahora (5 intentos fallidos)
      Por expirar    vence en 7 días o menos
      Activa         en cualquier otro caso
  * Nadie puede deshabilitarse, eliminarse ni quitarse el rol de Administrador a sí
    mismo, y siempre debe quedar al menos un administrador activo.
"""
import re
import secrets
import string
from datetime import date, datetime, timedelta

PATRON_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DIAS_AVISO_EXPIRACION = 7

ESTADOS = {
    "Activa": "success",
    "Por expirar": "warning",
    "Bloqueada": "danger",
    "Expirada": "secondary",
    "Deshabilitada": "secondary",
}


def _a_fecha(valor):
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return date.fromisoformat(str(valor)[:10])


def estado_cuenta(usuario, ahora=None):
    ahora = ahora or datetime.now()
    expira = _a_fecha(usuario.get("fecha_expiracion"))
    if not usuario.get("activo"):
        return "Deshabilitada"
    if expira and expira < ahora.date():
        return "Expirada"
    if usuario.get("bloqueado_hasta") and usuario["bloqueado_hasta"] > ahora:
        return "Bloqueada"
    if expira and expira <= ahora.date() + timedelta(days=DIAS_AVISO_EXPIRACION):
        return "Por expirar"
    return "Activa"


def password_temporal(longitud=12):
    """Contraseña aleatoria que siempre cumple la política de fortaleza."""
    simbolos = "!#$%*+-=?@"
    obligatorios = [secrets.choice(string.ascii_uppercase), secrets.choice(string.ascii_lowercase),
                    secrets.choice(string.digits), secrets.choice(simbolos)]
    alfabeto = string.ascii_letters + string.digits + simbolos
    resto = [secrets.choice(alfabeto) for _ in range(longitud - len(obligatorios))]
    caracteres = obligatorios + resto
    secrets.SystemRandom().shuffle(caracteres)
    return "".join(caracteres)


def validar_datos(datos, roles_validos, correo_duplicado=False, hoy=None):
    """Valida el formulario de usuario. Regresa un diccionario campo -> mensaje."""
    errores = {}
    if not datos.get("nombre"):
        errores["nombre"] = "El nombre es requerido."
    elif len(datos["nombre"]) > 100:
        errores["nombre"] = "El nombre admite como máximo 100 caracteres."
    if not datos.get("correo"):
        errores["correo"] = "El correo es requerido."
    elif not PATRON_CORREO.match(datos["correo"]):
        errores["correo"] = "El correo no tiene un formato válido."
    elif correo_duplicado:
        errores["correo"] = "Ya existe una cuenta con ese correo."
    if str(datos.get("id_rol")) not in {str(r) for r in roles_validos}:
        errores["id_rol"] = "Selecciona un rol."
    if datos.get("fecha_expiracion"):
        try:
            if _a_fecha(datos["fecha_expiracion"]) < (hoy or date.today()):
                errores["fecha_expiracion"] = "La fecha de expiración no puede estar en el pasado."
        except ValueError:
            errores["fecha_expiracion"] = "Fecha no válida."
    return errores


def puede_modificar(actor_id, objetivo, admins_activos, accion, nuevo_rol_es_admin=True):
    """Regresa None si la acción está permitida, o el motivo por el que no lo está.

    accion: 'deshabilitar' | 'eliminar' | 'cambiar_rol'
    """
    es_mismo = actor_id == objetivo["id_usuario"]
    es_admin_activo = objetivo.get("rol") == "Administrador" and objetivo.get("activo")
    if accion in ("deshabilitar", "eliminar") and es_mismo:
        return "No puedes deshabilitar ni eliminar tu propia cuenta."
    if accion == "cambiar_rol" and es_mismo and not nuevo_rol_es_admin:
        return "No puedes quitarte a ti mismo el rol de Administrador."
    if es_admin_activo and admins_activos <= 1 and (accion != "cambiar_rol" or not nuevo_rol_es_admin):
        return "Debe quedar al menos un administrador activo en la plataforma."
    return None
