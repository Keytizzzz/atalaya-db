"""Advertencias y predicciones (Unidad 6 · valor agregado).

Reglas simples de predicción propias del equipo, todas con REGRESIÓN LINEAL por
mínimos cuadrados (la misma de la Unidad 3, app/servicios/capacidad.py):

  1. Disco: con el histórico de datos + log se proyecta cuándo se acaba el
     espacio libre.                         rojo < 7 días · amarillo < 30 días
  2. Errores: con el conteo diario de errores de los últimos 14 días se calcula
     la tendencia. Si la pendiente es positiva se proyecta el total de la
     próxima semana.                        amarillo si crece · rojo si se duplica
  3. CPU: con el promedio por hora de las últimas 24 h se proyecta el uso a
     24 horas.                              amarillo > 70 % · rojo > 85 %
  4. Estado actual: servidor sin respuesta o con monitoreo pausado.
"""
from datetime import datetime, timedelta

from app.servicios.capacidad import regresion_lineal


def _recta(valores):
    """Regresión simple sobre x = 0, 1, 2, ... Regresa (pendiente, ordenada) o None."""
    n = len(valores)
    if n < 3:
        return None
    mx, my = (n - 1) / 2, sum(valores) / n
    sxx = sum((x - mx) ** 2 for x in range(n))
    b = sum((x - mx) * (y - my) for x, y in enumerate(valores)) / sxx
    return b, my - b * mx


def prediccion_disco(historia, disco_libre_mb):
    """historia = [(fecha, mb_usados)]. Regresa dict o None si no hay datos suficientes."""
    reg = regresion_lineal(historia)
    if not reg or disco_libre_mb is None:
        return None
    por_dia = reg["pendiente_dia"]
    dias = disco_libre_mb / por_dia if por_dia > 0 else None
    color = "success" if dias is None or dias >= 30 else ("warning" if dias >= 7 else "danger")
    return {"por_dia": round(por_dia, 2), "dias_para_llenar": round(dias, 1) if dias else None, "color": color,
            "r2": reg["r2"], "en_30": round(reg["en"](30), 1)}


def prediccion_errores(conteos_por_dia):
    """conteos_por_dia = lista de 14 enteros (del más viejo al de hoy)."""
    recta = _recta(conteos_por_dia)
    if not recta:
        return None
    b, a = recta
    n = len(conteos_por_dia)
    ultima_semana = sum(conteos_por_dia[-7:])
    proxima = max(0, round(sum(a + b * x for x in range(n, n + 7))))
    if b <= 0:
        color = "success"
    elif proxima >= 2 * max(1, ultima_semana):
        color = "danger"
    else:
        color = "warning"
    return {"pendiente": round(b, 2), "ultima_semana": ultima_semana, "proxima_semana": proxima, "color": color}


def prediccion_cpu(promedios_por_hora):
    """promedios_por_hora = lista de % de CPU (del más viejo al más reciente)."""
    recta = _recta(promedios_por_hora)
    if not recta:
        return None
    b, a = recta
    en_24 = max(0, min(100, a + b * (len(promedios_por_hora) - 1 + 24)))
    color = "danger" if en_24 > 85 else ("warning" if en_24 > 70 else "success")
    return {"pendiente": round(b, 2), "actual": round(promedios_por_hora[-1], 1), "en_24h": round(en_24, 1),
            "color": color}


def advertencias(srv, disco, errores, cpu):
    """Arma la lista de advertencias de un servidor ordenadas por gravedad."""
    lista = []
    if srv.get("estado_conexion") == "ERROR":
        lista.append(("danger", "bi-plug", "El servidor no responde."))
    if not srv.get("monitoreo_activo"):
        lista.append(("warning", "bi-pause-circle", "El monitoreo está pausado: no se generan predicciones nuevas."))
    if disco and disco["dias_para_llenar"] is not None and disco["color"] != "success":
        lista.append((disco["color"], "bi-device-hdd",
                      f"Al ritmo actual ({disco['por_dia']:,} MB/día) el disco se llenaría en {disco['dias_para_llenar']:,} días."))
    if errores and errores["color"] != "success":
        lista.append((errores["color"], "bi-exclamation-octagon",
                      f"Los errores van en aumento: {errores['ultima_semana']} la última semana, "
                      f"se proyectan {errores['proxima_semana']} para la próxima."))
    if cpu and cpu["color"] != "success":
        lista.append((cpu["color"], "bi-cpu", f"El uso de CPU podría llegar a {cpu['en_24h']} % en 24 horas."))
    orden = {"danger": 0, "warning": 1, "info": 2}
    return sorted(lista, key=lambda a: orden.get(a[0], 3))


def conteos_diarios(filas, dias=14, hoy=None):
    """filas = [{"dia": date, "n": int}] -> lista de 'dias' enteros rellenando los días sin errores con 0."""
    hoy = hoy or datetime.now().date()
    mapa = {(f["dia"].date() if isinstance(f["dia"], datetime) else f["dia"]): int(f["n"]) for f in filas}
    return [mapa.get(hoy - timedelta(days=d), 0) for d in range(dias - 1, -1, -1)]
