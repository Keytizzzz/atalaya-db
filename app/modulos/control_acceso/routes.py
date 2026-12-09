"""Control de acceso (Unidad 6 · Seguridad): usuarios de la plataforma, roles,
expiración, permisos por servidor (checklist), panel de credenciales y bitácora.

Solo el rol Administrador entra a este módulo.
"""
import csv
import io
from datetime import date, datetime, timedelta

import pyodbc
from flask import Blueprint, Response, abort, flash, redirect, render_template, request, session, url_for

from app.core import bitacora, db_meta, visitas
from app.core.decoradores import rol_requerido
from app.core.seguridad import hashear_password, validar_fortaleza
from app.servicios import control_acceso as ca

bp = Blueprint("control_acceso", __name__, url_prefix="/control-acceso")
solo_admin = rol_requerido("Administrador")


# ------------------------------------------------------------------ verificación en cada petición
@bp.before_app_request
def verificar_cuenta_vigente():
    """Si un administrador deshabilita, expira o cambia el rol de una cuenta, aplica de inmediato
    (no hasta que el usuario cierre sesión)."""
    if "id_usuario" not in session or not request.endpoint or request.endpoint == "static" \
            or request.endpoint.startswith("auth."):
        return None
    try:
        u = db_meta.consultar_uno(
            """SELECT u.activo, u.fecha_expiracion, r.nombre AS rol FROM dbo.usuarios u
               JOIN dbo.roles r ON r.id_rol = u.id_rol WHERE u.id_usuario = ?""", session["id_usuario"])
    except pyodbc.Error:
        return None                      # si AtalayaMeta no responde, el manejador de errores general lo informa
    if not u or ca.estado_cuenta(u) in ("Deshabilitada", "Expirada"):
        session.clear()
        flash("Tu cuenta fue deshabilitada o expiró. Contacta al administrador.", "warning")
        return redirect(url_for("auth.login"))
    if u["rol"] != session.get("rol"):
        session["rol"] = u["rol"]
    return None


# ------------------------------------------------------------------ utilidades
def _usuario(id_usuario):
    u = db_meta.consultar_uno(
        """SELECT u.*, r.nombre AS rol FROM dbo.usuarios u JOIN dbo.roles r ON r.id_rol = u.id_rol
           WHERE u.id_usuario = ?""", id_usuario)
    if not u:
        abort(404)
    return u


def _admins_activos():
    return db_meta.consultar_uno(
        """SELECT COUNT(*) AS n FROM dbo.usuarios u JOIN dbo.roles r ON r.id_rol = u.id_rol
           WHERE r.nombre = 'Administrador' AND u.activo = 1
             AND (u.fecha_expiracion IS NULL OR u.fecha_expiracion >= CAST(SYSDATETIME() AS DATE))""")["n"]


def _roles():
    return db_meta.consultar("SELECT id_rol, nombre, descripcion FROM dbo.roles ORDER BY id_rol")


def _servidores():
    return db_meta.consultar("SELECT id_servidor, alias, direccion, puerto FROM dbo.servidores ORDER BY alias")


def _guardar_checklist(id_usuario, ids_servidores):
    db_meta.ejecutar("DELETE FROM dbo.usuario_servidor WHERE id_usuario = ?", id_usuario)
    for id_srv in ids_servidores:
        db_meta.ejecutar("INSERT INTO dbo.usuario_servidor (id_usuario, id_servidor) VALUES (?, ?)", id_usuario, id_srv)


def _leer_formulario():
    datos = {k: request.form.get(k, "").strip() for k in ("nombre", "correo", "id_rol", "fecha_expiracion")}
    datos["correo"] = datos["correo"].lower()
    datos["activo"] = request.form.get("activo") == "on"
    validos = {s["id_servidor"] for s in _servidores()}
    datos["servidores"] = [int(x) for x in request.form.getlist("servidores") if x.isdigit() and int(x) in validos]
    return datos


# ------------------------------------------------------------------ panel y lista
@bp.route("/")
@solo_admin
def principal():
    usuarios = db_meta.consultar(
        """SELECT u.id_usuario, u.nombre, u.correo, u.activo, u.fecha_expiracion, u.bloqueado_hasta, u.ultimo_acceso,
                  u.fecha_creacion, r.nombre AS rol,
                  (SELECT COUNT(*) FROM dbo.usuario_servidor us WHERE us.id_usuario = u.id_usuario) AS servidores
           FROM dbo.usuarios u JOIN dbo.roles r ON r.id_rol = u.id_rol ORDER BY u.nombre""")
    for u in usuarios:
        u["estado"] = ca.estado_cuenta(u)
        u["color"] = ca.ESTADOS[u["estado"]]
    q = request.args.get("q", "").strip().lower()
    filtro_estado = request.args.get("estado", "")
    visibles = [u for u in usuarios if (not q or q in u["nombre"].lower() or q in u["correo"])
                and (not filtro_estado or u["estado"] == filtro_estado)]

    roles = {}
    for u in usuarios:
        roles[u["rol"]] = roles.get(u["rol"], 0) + 1
    estados = {e: sum(1 for u in usuarios if u["estado"] == e) for e in ca.ESTADOS}
    credenciales_srv = db_meta.consultar_uno(
        "SELECT COUNT(*) AS n FROM dbo.servidores WHERE password_cifrada IS NOT NULL")["n"]
    actividad = db_meta.consultar(
        """SELECT TOP 8 b.fecha, b.accion, b.detalle, u.nombre FROM dbo.bitacora_actividad b
           LEFT JOIN dbo.usuarios u ON u.id_usuario = b.id_usuario ORDER BY b.fecha DESC""")
    visitas.registrar_visita("Control de acceso")
    return render_template("control_acceso/panel.html", usuarios=visibles, total=len(usuarios), roles=roles,
                           estados=estados, colores=ca.ESTADOS, credenciales_srv=credenciales_srv, actividad=actividad,
                           q=q, filtro_estado=filtro_estado, es_favorito=visitas.es_favorito(request.full_path.rstrip("?")))


@bp.route("/usuarios/nuevo", methods=["GET", "POST"])
@solo_admin
def nuevo():
    roles, servidores = _roles(), _servidores()
    datos = {"activo": True, "servidores": [], "id_rol": str(next((r["id_rol"] for r in roles if r["nombre"] == "Usuario"), ""))}
    errores = {}
    if request.method == "POST":
        datos = _leer_formulario()
        duplicado = db_meta.consultar_uno("SELECT 1 AS x FROM dbo.usuarios WHERE correo = ?", datos["correo"]) is not None
        errores = ca.validar_datos(datos, [r["id_rol"] for r in roles], duplicado)
        generar = request.form.get("modo_password") != "manual"
        password = ca.password_temporal() if generar else request.form.get("password", "")
        if not generar:
            fallas = validar_fortaleza(password)
            if fallas:
                errores["password"] = " ".join(fallas)
        if not errores:
            nuevo_id = db_meta.insertar(
                """INSERT INTO dbo.usuarios (nombre, correo, password_hash, id_rol, activo, fecha_expiracion)
                   OUTPUT INSERTED.id_usuario VALUES (?, ?, ?, ?, ?, ?)""",
                datos["nombre"], datos["correo"], hashear_password(password), int(datos["id_rol"]),
                datos["activo"], datos["fecha_expiracion"] or None)
            _guardar_checklist(nuevo_id, datos["servidores"])
            bitacora.registrar("USUARIO_CREADO", f"{datos['nombre']} <{datos['correo']}> · rol {datos['id_rol']} · "
                                                 f"{len(datos['servidores'])} servidores")
            if generar:
                flash(f"Cuenta creada. Contraseña temporal de {datos['correo']}: {password} "
                      "— cópiala ahora, no se volverá a mostrar.", "warning")
            else:
                flash(f"Cuenta de {datos['correo']} creada.", "success")
            return redirect(url_for("control_acceso.principal"))
    return render_template("control_acceso/formulario.html", datos=datos, errores=errores, roles=roles,
                           servidores=servidores, editando=False)


@bp.route("/usuarios/<int:id_usuario>/editar", methods=["GET", "POST"])
@solo_admin
def editar(id_usuario):
    u = _usuario(id_usuario)
    roles, servidores = _roles(), _servidores()
    datos = {"nombre": u["nombre"], "correo": u["correo"], "id_rol": str(u["id_rol"]), "activo": bool(u["activo"]),
             "fecha_expiracion": u["fecha_expiracion"].isoformat() if u["fecha_expiracion"] else "",
             "servidores": [f["id_servidor"] for f in db_meta.consultar(
                 "SELECT id_servidor FROM dbo.usuario_servidor WHERE id_usuario = ?", id_usuario)]}
    errores = {}
    if request.method == "POST":
        datos = _leer_formulario()
        duplicado = db_meta.consultar_uno("SELECT 1 AS x FROM dbo.usuarios WHERE correo = ? AND id_usuario <> ?",
                                          datos["correo"], id_usuario) is not None
        errores = ca.validar_datos(datos, [r["id_rol"] for r in roles], duplicado)
        if datos["fecha_expiracion"] and str(u["fecha_expiracion"] or "") == datos["fecha_expiracion"]:
            errores.pop("fecha_expiracion", None)        # una fecha ya guardada puede quedarse aunque haya pasado
        nombre_rol = next((r["nombre"] for r in roles if str(r["id_rol"]) == datos["id_rol"]), "")
        motivo = None
        if nombre_rol != u["rol"]:
            motivo = ca.puede_modificar(session["id_usuario"], u, _admins_activos(), "cambiar_rol",
                                        nuevo_rol_es_admin=nombre_rol == "Administrador")
        if not motivo and u["activo"] and not datos["activo"]:
            motivo = ca.puede_modificar(session["id_usuario"], u, _admins_activos(), "deshabilitar")
        if motivo:
            errores["general"] = motivo
        if not errores:
            db_meta.ejecutar(
                """UPDATE dbo.usuarios SET nombre = ?, correo = ?, id_rol = ?, activo = ?, fecha_expiracion = ?
                   WHERE id_usuario = ?""",
                datos["nombre"], datos["correo"], int(datos["id_rol"]), datos["activo"],
                datos["fecha_expiracion"] or None, id_usuario)
            _guardar_checklist(id_usuario, datos["servidores"])
            cambios = [f"rol {u['rol']} → {nombre_rol}"] if nombre_rol != u["rol"] else []
            if bool(u["activo"]) != datos["activo"]:
                cambios.append("habilitada" if datos["activo"] else "deshabilitada")
            cambios.append(f"expira {datos['fecha_expiracion'] or 'nunca'}")
            cambios.append(f"{len(datos['servidores'])} servidores")
            bitacora.registrar("USUARIO_EDITADO", f"{u['correo']} · " + " · ".join(cambios))
            flash(f"Cuenta de {datos['correo']} actualizada.", "success")
            return redirect(url_for("control_acceso.principal"))
    return render_template("control_acceso/formulario.html", datos=datos, errores=errores, roles=roles,
                           servidores=servidores, editando=True, usuario=u, estado=ca.estado_cuenta(u))


# ------------------------------------------------------------------ acciones rápidas
@bp.route("/usuarios/<int:id_usuario>/alternar", methods=["POST"])
@solo_admin
def alternar(id_usuario):
    u = _usuario(id_usuario)
    if u["activo"]:
        motivo = ca.puede_modificar(session["id_usuario"], u, _admins_activos(), "deshabilitar")
        if motivo:
            flash(motivo, "danger")
            return redirect(url_for("control_acceso.principal"))
    db_meta.ejecutar("UPDATE dbo.usuarios SET activo = ? WHERE id_usuario = ?", not u["activo"], id_usuario)
    bitacora.registrar("USUARIO_DESHABILITADO" if u["activo"] else "USUARIO_HABILITADO", u["correo"])
    flash(f"La cuenta de {u['correo']} ahora está {'deshabilitada' if u['activo'] else 'habilitada'}.", "info")
    return redirect(url_for("control_acceso.principal"))


@bp.route("/usuarios/<int:id_usuario>/restablecer", methods=["POST"])
@solo_admin
def restablecer(id_usuario):
    u = _usuario(id_usuario)
    temporal = ca.password_temporal()
    db_meta.ejecutar("""UPDATE dbo.usuarios SET password_hash = ?, intentos_fallidos = 0, bloqueado_hasta = NULL
                        WHERE id_usuario = ?""", hashear_password(temporal), id_usuario)
    db_meta.ejecutar("UPDATE dbo.tokens_recuperacion SET usado = 1 WHERE id_usuario = ?", id_usuario)
    bitacora.registrar("PASSWORD_RESTABLECIDA", f"{u['correo']} (por un administrador)")
    flash(f"Contraseña temporal de {u['correo']}: {temporal} — cópiala ahora, no se volverá a mostrar.", "warning")
    return redirect(url_for("control_acceso.principal"))


@bp.route("/usuarios/<int:id_usuario>/desbloquear", methods=["POST"])
@solo_admin
def desbloquear(id_usuario):
    u = _usuario(id_usuario)
    db_meta.ejecutar("UPDATE dbo.usuarios SET intentos_fallidos = 0, bloqueado_hasta = NULL WHERE id_usuario = ?",
                     id_usuario)
    bitacora.registrar("USUARIO_DESBLOQUEADO", u["correo"])
    flash(f"Se desbloqueó la cuenta de {u['correo']}.", "success")
    return redirect(url_for("control_acceso.principal"))


@bp.route("/usuarios/<int:id_usuario>/eliminar", methods=["POST"])
@solo_admin
def eliminar(id_usuario):
    u = _usuario(id_usuario)
    motivo = ca.puede_modificar(session["id_usuario"], u, _admins_activos(), "eliminar")
    if motivo:
        flash(motivo, "danger")
        return redirect(url_for("control_acceso.principal"))
    # Las tablas que apuntan al usuario sin borrado en cascada (bitácora, respaldos, servidores registrados...)
    # conservan sus registros con el usuario en NULL: la auditoría no se pierde.
    referencias = db_meta.consultar(
        """SELECT OBJECT_SCHEMA_NAME(fk.parent_object_id) AS esquema, OBJECT_NAME(fk.parent_object_id) AS tabla,
                  c.name AS columna
           FROM sys.foreign_keys fk
           JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
           JOIN sys.columns c ON c.object_id = fkc.parent_object_id AND c.column_id = fkc.parent_column_id
           WHERE fk.referenced_object_id = OBJECT_ID('dbo.usuarios') AND fk.delete_referential_action = 0
             AND c.is_nullable = 1""")
    bitacora.registrar("USUARIO_ELIMINADO", f"{u['nombre']} <{u['correo']}> · rol {u['rol']}")
    for r in referencias:
        tabla = f"[{r['esquema']}].[{r['tabla']}]"
        columna = f"[{r['columna']}]"
        db_meta.ejecutar(f"UPDATE {tabla} SET {columna} = NULL WHERE {columna} = ?", id_usuario)
    db_meta.ejecutar("DELETE FROM dbo.usuarios WHERE id_usuario = ?", id_usuario)
    flash(f"Se eliminó la cuenta de {u['correo']}. Sus registros en la bitácora se conservan.", "info")
    return redirect(url_for("control_acceso.principal"))


# ------------------------------------------------------------------ bitácora de actividad
@bp.route("/bitacora")
@solo_admin
def bitacora_actividad():
    f = {k: request.args.get(k, "").strip() for k in ("usuario", "accion", "q", "desde", "hasta")}
    condiciones, parametros = ["1 = 1"], []
    if f["usuario"].isdigit():
        condiciones.append("b.id_usuario = ?")
        parametros.append(int(f["usuario"]))
    if f["accion"]:
        condiciones.append("b.accion = ?")
        parametros.append(f["accion"])
    if f["q"]:
        condiciones.append("(b.detalle LIKE ? OR b.ip LIKE ?)")
        parametros += [f"%{f['q']}%", f"%{f['q']}%"]
    for campo, operador, extra in (("desde", ">=", 0), ("hasta", "<", 1)):
        try:
            parametros.append(datetime.strptime(f[campo], "%Y-%m-%d") + timedelta(days=extra))
            condiciones.append(f"b.fecha {operador} ?")
        except ValueError:
            pass
    pagina = max(1, int(request.args.get("pagina", "1"))) if request.args.get("pagina", "1").isdigit() else 1
    por_pagina = 100
    donde = " AND ".join(condiciones)
    total = db_meta.consultar_uno(f"SELECT COUNT(*) AS n FROM dbo.bitacora_actividad b WHERE {donde}", *parametros)["n"]

    if request.args.get("formato") == "csv":
        filas = db_meta.consultar(
            f"""SELECT b.fecha, u.nombre, u.correo, b.accion, b.detalle, b.ip FROM dbo.bitacora_actividad b
                LEFT JOIN dbo.usuarios u ON u.id_usuario = b.id_usuario WHERE {donde} ORDER BY b.fecha DESC""",
            *parametros)
        salida = io.StringIO()
        escritor = csv.writer(salida)
        escritor.writerow(["Fecha", "Usuario", "Correo", "Acción", "Detalle", "IP"])
        for x in filas:
            escritor.writerow([x["fecha"].strftime("%Y-%m-%d %H:%M:%S"), x["nombre"] or "", x["correo"] or "",
                               x["accion"], x["detalle"] or "", x["ip"] or ""])
        bitacora.registrar("BITACORA_EXPORTADA", f"{len(filas)} registros")
        return Response("﻿" + salida.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=bitacora_{date.today():%Y%m%d}.csv"})

    registros = db_meta.consultar(
        f"""SELECT b.*, u.nombre, u.correo FROM dbo.bitacora_actividad b
            LEFT JOIN dbo.usuarios u ON u.id_usuario = b.id_usuario WHERE {donde}
            ORDER BY b.fecha DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""",
        *parametros, (pagina - 1) * por_pagina, por_pagina)
    acciones = [a["accion"] for a in db_meta.consultar(
        "SELECT DISTINCT accion FROM dbo.bitacora_actividad ORDER BY accion")]
    usuarios = db_meta.consultar("SELECT id_usuario, nombre FROM dbo.usuarios ORDER BY nombre")
    visitas.registrar_visita("Bitácora de actividad")
    return render_template("control_acceso/bitacora.html", registros=registros, f=f, acciones=acciones,
                           usuarios=usuarios, total=total, pagina=pagina,
                           paginas=max(1, (total + por_pagina - 1) // por_pagina))
