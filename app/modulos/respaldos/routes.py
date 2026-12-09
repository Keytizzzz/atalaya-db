"""Respaldo y recuperación (Unidad 5).

Pestañas: Activas (operaciones en curso con su avance), Historial (bitácora de
Atalaya: quién pidió qué y con qué resultado) e Insight (indicadores de msdb).
Los respaldos y restauraciones corren en un hilo en segundo plano para que la
página no se quede esperando; su avance se lee de sys.dm_exec_requests.
"""
import threading

import pyodbc
from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session,
                   url_for)

from app.core import bitacora, db_meta, visitas
from app.core.conector import ErrorConexion, conectar
from app.core.decoradores import acceso_servidor, es_admin, login_requerido
from app.core.seleccion import servidor_seleccionado
from app.servicios import catalogo_sqlserver as cat
from app.servicios import respaldos as rsp

bp = Blueprint("respaldos", __name__, url_prefix="/respaldos")

PESTANAS = {"activas": "Activas", "historial": "Historial", "insight": "Insight"}


def _servidor(id_servidor):
    srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
    if not srv:
        abort(404)
    return srv


def _solo_admin():
    if not es_admin():
        abort(403)


# ------------------------------------------------------------------ ejecución en segundo plano
def _registrar_operacion(id_servidor, bd, operacion, tipo=None, destino=None, opciones=None):
    return db_meta.insertar(
        """INSERT INTO dbo.operaciones_respaldo (id_servidor, base_datos, operacion, tipo, destino, opciones,
                                                 estado, solicitado_por)
           OUTPUT INSERTED.id_operacion VALUES (?, ?, ?, ?, ?, ?, 'EN_PROCESO', ?)""",
        id_servidor, bd, operacion, tipo, destino, opciones, session["id_usuario"])


def _en_segundo_plano(id_operacion, id_servidor, id_usuario, funcion, *args):
    """Ejecuta la operación en un hilo y actualiza su fila de operaciones_respaldo al terminar."""
    app = current_app._get_current_object()

    def tarea():
        with app.app_context():
            srv = db_meta.consultar_uno("SELECT * FROM dbo.servidores WHERE id_servidor = ?", id_servidor)
            try:
                conn = conectar(srv, timeout=15)
                try:
                    resultado = funcion(conn, *args)
                finally:
                    conn.close()
                db_meta.ejecutar(
                    """UPDATE dbo.operaciones_respaldo SET estado = 'EXITOSO', fecha_fin = SYSDATETIME(),
                       archivo = ?, tamano_mb = ?, detalle = ? WHERE id_operacion = ?""",
                    resultado.get("archivo"), resultado.get("tamano_mb"),
                    resultado["mensaje"] + ("\n\n" + "\n".join(resultado["sentencias"]) if resultado.get("sentencias") else ""),
                    id_operacion)
                db_meta.ejecutar("INSERT INTO dbo.notificaciones (id_servidor, id_usuario, tipo, mensaje) VALUES (?, ?, 'success', ?)",
                                 id_servidor, id_usuario, f"{srv['alias']}: {resultado['mensaje']}"[:500])
                bitacora.registrar("RESPALDO_OPERACION_OK", f"#{id_operacion} · {srv['alias']} · {resultado['mensaje']}",
                                   id_usuario=id_usuario)
            except Exception as e:  # noqa: BLE001  - cualquier falla debe quedar registrada
                mensaje = str(e) if isinstance(e, (rsp.ErrorRespaldo, ErrorConexion, ValueError)) \
                    else f"SQL Server rechazó la operación: {e}"
                db_meta.ejecutar(
                    """UPDATE dbo.operaciones_respaldo SET estado = 'ERROR', fecha_fin = SYSDATETIME(),
                       mensaje_error = ? WHERE id_operacion = ?""", mensaje, id_operacion)
                db_meta.ejecutar("INSERT INTO dbo.notificaciones (id_servidor, id_usuario, tipo, mensaje) VALUES (?, ?, 'danger', ?)",
                                 id_servidor, id_usuario, f"{srv['alias']}: falló la operación #{id_operacion}. {mensaje}"[:500])
                bitacora.registrar("RESPALDO_OPERACION_ERROR", f"#{id_operacion} · {srv['alias']} · {mensaje}"[:1000],
                                   id_usuario=id_usuario)
            finally:
                db_meta.cerrar_conexion()

    threading.Thread(target=tarea, daemon=True, name=f"atalaya-respaldo-{id_operacion}").start()


# ------------------------------------------------------------------ pantallas
@bp.route("/")
@login_requerido
def principal():
    servidores, srv = servidor_seleccionado()
    pestana = request.args.get("pestana", "activas")
    pestana = pestana if pestana in PESTANAS else "activas"
    contexto = {"servidores": servidores, "srv": srv, "pestana": pestana, "pestanas": PESTANAS, "error": None,
                "en_proceso": [], "activas": [], "historial": [], "insight": None, "ultimos": [],
                "es_favorito": visitas.es_favorito(request.full_path.rstrip("?"))}
    if not srv:
        return render_template("respaldos/panel.html", **contexto)
    id_srv = srv["id_servidor"]

    if pestana == "activas":
        contexto["en_proceso"] = _en_proceso(id_srv)
        try:
            conn = conectar(srv)
            try:
                contexto["activas"] = rsp.operaciones_activas(conn)
            finally:
                conn.close()
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            contexto["error"] = str(e)

    elif pestana == "historial":
        filtros = {k: request.args.get(k, "") for k in ("operacion", "estado", "bd")}
        condiciones, parametros = ["o.id_servidor = ?"], [id_srv]
        if filtros["operacion"]:
            condiciones.append("o.operacion = ?")
            parametros.append(filtros["operacion"])
        if filtros["estado"]:
            condiciones.append("o.estado = ?")
            parametros.append(filtros["estado"])
        if filtros["bd"]:
            condiciones.append("o.base_datos = ?")
            parametros.append(filtros["bd"])
        contexto["historial"] = db_meta.consultar(
            f"""SELECT TOP 300 o.*, u.nombre AS solicitante,
                       DATEDIFF(SECOND, o.fecha_solicitud, ISNULL(o.fecha_fin, SYSDATETIME())) AS duracion_seg
                FROM dbo.operaciones_respaldo o LEFT JOIN dbo.usuarios u ON u.id_usuario = o.solicitado_por
                WHERE {' AND '.join(condiciones)} ORDER BY o.fecha_solicitud DESC""", *parametros)
        contexto["filtros"] = filtros
        contexto["bases_historial"] = [f["base_datos"] for f in db_meta.consultar(
            "SELECT DISTINCT base_datos FROM dbo.operaciones_respaldo WHERE id_servidor = ? ORDER BY base_datos", id_srv)]

    else:   # insight
        resumen = db_meta.consultar_uno(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN estado = 'EXITOSO' THEN 1 ELSE 0 END) AS exitosas,
                      SUM(CASE WHEN estado = 'ERROR' THEN 1 ELSE 0 END) AS fallidas
               FROM dbo.operaciones_respaldo
               WHERE id_servidor = ? AND fecha_solicitud >= DATEADD(DAY, -30, SYSDATETIME())""", id_srv)
        try:
            conn = conectar(srv)
            try:
                contexto["insight"] = rsp.indicadores(conn, dias=30)
                ultimos = cat.ultimo_respaldo_por_bd(conn)
            finally:
                conn.close()
            from datetime import datetime
            ahora = datetime.now()
            for u in ultimos:
                horas = (ahora - u["ultimo_respaldo"]).total_seconds() / 3600 if u["ultimo_respaldo"] else None
                u["horas"] = round(horas, 1) if horas is not None else None
                u["color"] = "danger" if horas is None or horas > 168 else ("warning" if horas > 24 else "success")
            contexto["ultimos"] = ultimos
        except (ErrorConexion, ValueError, pyodbc.Error) as e:
            contexto["error"] = str(e)
        contexto["resumen_atalaya"] = resumen

    visitas.registrar_visita("Respaldos")
    return render_template("respaldos/panel.html", **contexto)


def _en_proceso(id_servidor):
    return db_meta.consultar(
        """SELECT o.id_operacion, o.base_datos, o.operacion, o.tipo, o.fecha_solicitud, u.nombre AS solicitante,
                  DATEDIFF(SECOND, o.fecha_solicitud, SYSDATETIME()) AS segundos
           FROM dbo.operaciones_respaldo o LEFT JOIN dbo.usuarios u ON u.id_usuario = o.solicitado_por
           WHERE o.id_servidor = ? AND o.estado = 'EN_PROCESO' ORDER BY o.fecha_solicitud""", id_servidor)


@bp.route("/<int:id_servidor>/activas.json")
@acceso_servidor
def activas_json(id_servidor):
    """Lo consulta la pestaña Activas cada 3 segundos para mover las barras de avance."""
    srv = _servidor(id_servidor)
    activas = []
    try:
        conn = conectar(srv, timeout=5)
        try:
            activas = rsp.operaciones_activas(conn)
        finally:
            conn.close()
    except (ErrorConexion, ValueError, pyodbc.Error):
        pass
    en_proceso = _en_proceso(id_servidor)
    return jsonify({
        "en_proceso": [{"id": o["id_operacion"], "bd": o["base_datos"], "operacion": o["operacion"]} for o in en_proceso],
        "activas": [{"sesion": a["session_id"], "comando": a["comando"], "bd": a["base_datos"],
                     "avance": float(a["avance"] or 0), "minutos": float(a["minutos_restantes"] or 0)} for a in activas],
    })


@bp.route("/<int:id_servidor>/nuevo", methods=["GET", "POST"])
@acceso_servidor
def nuevo(id_servidor):
    _solo_admin()
    srv = _servidor(id_servidor)
    try:
        conn = conectar(srv)
        try:
            bases = rsp.bases_respaldables(conn)
            rutas = cat.rutas_por_defecto(conn)
        finally:
            conn.close()
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e), "danger")
        return redirect(url_for("respaldos.principal", servidor=id_servidor))

    datos = {"base_datos": request.args.get("bd", ""), "tipo": "COMPLETO", "destino": "local",
             "carpeta": "/var/opt/mssql/backup/" if rutas["separador"] == "/" else "",
             "compresion": True, "truncar_log": True, "copy_only": False, "cifrado": False}
    errores = {}
    if request.method == "POST":
        datos.update({k: request.form.get(k, "").strip() for k in ("base_datos", "tipo", "destino", "carpeta")})
        datos.update({k: request.form.get(k) == "on" for k in ("compresion", "truncar_log", "copy_only", "cifrado")})
        if not datos["base_datos"]:
            errores["base_datos"] = "Selecciona la base de datos."
        elif datos["base_datos"] not in {b["nombre"] for b in bases}:
            errores["base_datos"] = "La base de datos no existe en este servidor."
        if datos["tipo"] not in rsp.TIPOS:
            errores["tipo"] = "Selecciona el tipo de respaldo."
        carpeta = rutas["respaldo"]
        if datos["destino"] == "personalizado":
            try:
                carpeta = rsp.validar_carpeta(datos["carpeta"])
            except rsp.ErrorRespaldo as e:
                errores["carpeta"] = str(e)
        elif datos["destino"] != "local":
            errores["destino"] = "Selecciona el destino."
        if not errores:
            archivo = rsp.nombre_archivo(carpeta, datos["base_datos"], datos["tipo"])
            try:
                _, descripcion = rsp.construir_respaldo(datos["base_datos"], datos["tipo"], archivo, datos["compresion"],
                                                        datos["truncar_log"], datos["copy_only"], datos["cifrado"])
                conn = conectar(srv)
                try:
                    rsp.validar(conn, datos["base_datos"], datos["tipo"])
                finally:
                    conn.close()
            except rsp.ErrorRespaldo as e:
                errores["general"] = str(e)
            except (ErrorConexion, ValueError, pyodbc.Error) as e:
                errores["general"] = str(e)[:400]
        if not errores:
            id_op = _registrar_operacion(id_servidor, datos["base_datos"], "RESPALDO", datos["tipo"],
                                         "Local" if datos["destino"] == "local" else carpeta, descripcion)
            bitacora.registrar("RESPALDO_SOLICITADO",
                               f"#{id_op} · {srv['alias']} · {datos['base_datos']} · {datos['tipo']} · {descripcion}")
            _en_segundo_plano(id_op, id_servidor, session["id_usuario"], rsp.ejecutar_respaldo, datos["base_datos"],
                              datos["tipo"], archivo, datos["compresion"], datos["truncar_log"], datos["copy_only"],
                              datos["cifrado"])
            flash(f"Respaldo #{id_op} en proceso. Archivo: {archivo}", "info")
            return redirect(url_for("respaldos.principal", servidor=id_servidor, pestana="activas"))

    visitas.registrar_visita("Nuevo respaldo")
    return render_template("respaldos/nuevo.html", srv=srv, bases=bases, rutas=rutas, datos=datos, errores=errores,
                           tipos=rsp.TIPOS)


@bp.route("/<int:id_servidor>/restaurar", methods=["GET", "POST"])
@acceso_servidor
def restaurar(id_servidor):
    _solo_admin()
    srv = _servidor(id_servidor)
    bd = request.values.get("bd", "")
    respaldos, bases, rutas = [], [], None
    try:
        conn = conectar(srv)
        try:
            bases = sorted({r["base_datos"] for r in rsp.historial_msdb(conn, dias=60)})
            rutas = cat.rutas_por_defecto(conn)
            if bd:
                respaldos = rsp.historial_msdb(conn, bd=bd, dias=60)
                for r in respaldos[:60]:
                    r["existe"] = rsp.archivo_existe(conn, r["archivo"])
        finally:
            conn.close()
    except (ErrorConexion, ValueError, pyodbc.Error) as e:
        flash(str(e)[:400], "danger")
        return redirect(url_for("respaldos.principal", servidor=id_servidor))

    if request.method == "POST":
        try:
            id_set = int(request.form.get("id_set", "0"))
        except ValueError:
            id_set = 0
        destino = request.form.get("destino", "").strip() if request.form.get("modo") == "nueva" else bd
        try:
            cadena = rsp.cadena_restauracion(respaldos, id_set)       # se valida antes de lanzar el hilo
        except rsp.ErrorRespaldo as e:
            flash(str(e), "danger")
            return redirect(url_for("respaldos.restaurar", id_servidor=id_servidor, bd=bd))
        if not destino:
            flash("Escribe el nombre de la base de datos nueva.", "danger")
            return redirect(url_for("respaldos.restaurar", id_servidor=id_servidor, bd=bd))
        id_op = _registrar_operacion(id_servidor, destino, "RESTAURACION", rsp.TIPO_MSDB[cadena[-1]["tipo"]],
                                     cadena[-1]["archivo"],
                                     f"Desde {bd} · {len(cadena)} archivos · " + ("sobrescribe" if destino == bd else "base nueva"))
        bitacora.registrar("RESTAURACION_SOLICITADA", f"#{id_op} · {srv['alias']} · {bd} → {destino}")
        _en_segundo_plano(id_op, id_servidor, session["id_usuario"], rsp.restaurar, respaldos, id_set, destino, rutas)
        flash(f"Restauración #{id_op} en proceso ({len(cadena)} archivos).", "info")
        return redirect(url_for("respaldos.principal", servidor=id_servidor, pestana="activas"))

    # Vista previa de la cadena de cada respaldo (para mostrar qué archivos se usarían)
    for r in respaldos:
        try:
            r["cadena"] = len(rsp.cadena_restauracion(respaldos, r["backup_set_id"]))
        except rsp.ErrorRespaldo:
            r["cadena"] = None
    visitas.registrar_visita("Restaurar respaldo")
    return render_template("respaldos/restaurar.html", srv=srv, bd=bd, bases=bases, respaldos=respaldos)


@bp.route("/<int:id_servidor>/limpieza", methods=["POST"])
@acceso_servidor
def limpieza(id_servidor):
    _solo_admin()
    srv = _servidor(id_servidor)
    bd = request.form.get("bd", "").strip() or None
    try:
        dias = int(request.form.get("dias", "0"))
    except ValueError:
        dias = 0
    id_op = _registrar_operacion(id_servidor, bd or "(todas)", "LIMPIEZA", None, None, f"Más de {dias} días")
    try:
        conn = conectar(srv, timeout=15)
        try:
            resultado = rsp.limpiar(conn, dias, bd)
        finally:
            conn.close()
        detalle = resultado["mensaje"] + "\n\nEliminados:\n" + "\n".join(resultado["eliminados"] or ["(ninguno)"])
        if resultado["fallidos"]:
            detalle += "\n\nCon error:\n" + "\n".join(resultado["fallidos"])
        db_meta.ejecutar("""UPDATE dbo.operaciones_respaldo SET estado = ?, fecha_fin = SYSDATETIME(), detalle = ?,
                            mensaje_error = ? WHERE id_operacion = ?""",
                         "ERROR" if resultado["fallidos"] and not resultado["eliminados"] else "EXITOSO", detalle,
                         "\n".join(resultado["fallidos"]) or None, id_op)
        bitacora.registrar("LIMPIEZA_RESPALDOS", f"#{id_op} · {srv['alias']} · {resultado['mensaje']}")
        flash(resultado["mensaje"], "warning" if resultado["fallidos"] else "success")
    except (rsp.ErrorRespaldo, ErrorConexion, ValueError, pyodbc.Error) as e:
        db_meta.ejecutar("""UPDATE dbo.operaciones_respaldo SET estado = 'ERROR', fecha_fin = SYSDATETIME(),
                            mensaje_error = ? WHERE id_operacion = ?""", str(e)[:4000], id_op)
        bitacora.registrar("LIMPIEZA_RESPALDOS_ERROR", f"#{id_op} · {srv['alias']} · {e}"[:1000])
        flash(str(e)[:400], "danger")
    return redirect(url_for("respaldos.principal", servidor=id_servidor, pestana="historial"))
