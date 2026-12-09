"""Configuración de la instancia (Unidad 4 · Operación y mantenimiento).

Lee sys.configurations, compara cada opción contra las BUENAS PRÁCTICAS del equipo
y permite cambiarla con sp_configure + RECONFIGURE.

  Opción                          Recomendado                         Por qué
  ------------------------------  ----------------------------------  --------------------------------------------
  max server memory (MB)          memoria total - 15 % (mín. 1 GB      el valor por omisión (2147483647) deja que
                                  libre para el sistema operativo)    SQL Server tome toda la RAM del equipo
  cost threshold for parallelism  50 (aceptable desde 25)             5 hace que hasta consultas baratas usen
                                                                      varios núcleos (esperas CXPACKET)
  max degree of parallelism       núcleos, máximo 8                   recomendación de Microsoft por nodo NUMA
  optimize for ad hoc workloads   1                                   evita llenar la caché con planes de un uso
  backup compression default      1                                   respaldos más pequeños y rápidos
  backup checksum default         1                                   detecta páginas dañadas al respaldar
  remote admin connections        1                                   permite la conexión de emergencia (DAC)
  xp_cmdshell, Ole Automation,    0                                   superficie de ataque: ejecutan comandos
  Ad Hoc Distributed Queries                                          del sistema operativo o fuentes externas
  priority boost, lightweight     0                                   opciones obsoletas que causan inestabilidad
  pooling
"""
from app.core.conector import consultar, consultar_uno


class ErrorConfiguracion(Exception):
    pass


def _memoria_recomendada(info):
    total = int(info.get("memoria_total_mb") or 0)
    if not total:
        return None
    return max(512, int(total - max(1024, total * 0.15)))


def _maxdop_recomendado(info):
    return min(8, int(info.get("nucleos") or 1))


# nombre -> (categoría, función(valor, info) -> (ok, recomendado), explicación)
REGLAS = {
    "max server memory (MB)": (
        "Memoria",
        lambda v, i: (v != 2147483647 and (_memoria_recomendada(i) is None or v <= _memoria_recomendada(i) * 1.05),
                      _memoria_recomendada(i)),
        "Con el valor por omisión SQL Server puede tomar toda la memoria y dejar sin RAM al sistema operativo."),
    "cost threshold for parallelism": (
        "Paralelismo", lambda v, i: (v >= 25, 50),
        "Con 5 (por omisión) hasta consultas baratas se reparten en varios núcleos y generan esperas CXPACKET."),
    "max degree of parallelism": (
        "Paralelismo",
        lambda v, i: ((v == 0 and int(i.get("nucleos") or 1) <= 8) or 1 <= v <= 8, _maxdop_recomendado(i)),
        "Limita cuántos núcleos usa una sola consulta. Microsoft recomienda no pasar de 8."),
    "optimize for ad hoc workloads": (
        "Rendimiento", lambda v, i: (v == 1, 1),
        "Guarda solo un 'esqueleto' del plan la primera vez que se ejecuta una consulta; ahorra memoria de caché."),
    "backup compression default": (
        "Respaldos", lambda v, i: (v == 1, 1), "Los respaldos ocupan menos y terminan más rápido."),
    "backup checksum default": (
        "Respaldos", lambda v, i: (v == 1, 1), "Verifica cada página al respaldar para detectar corrupción a tiempo."),
    "remote admin connections": (
        "Seguridad", lambda v, i: (v == 1, 1),
        "Permite la conexión dedicada de administrador (DAC) desde otro equipo cuando el servidor no responde."),
    "xp_cmdshell": (
        "Seguridad", lambda v, i: (v == 0, 0),
        "Permite ejecutar comandos del sistema operativo desde T-SQL: un atacante con acceso SQL tendría control del equipo."),
    "Ole Automation Procedures": (
        "Seguridad", lambda v, i: (v == 0, 0), "Permite crear objetos COM desde T-SQL; amplía la superficie de ataque."),
    "Ad Hoc Distributed Queries": (
        "Seguridad", lambda v, i: (v == 0, 0), "Permite OPENROWSET/OPENDATASOURCE hacia fuentes externas sin servidor vinculado."),
    "priority boost": (
        "Estabilidad", lambda v, i: (v == 0, 0), "Opción obsoleta: puede quitarle CPU al sistema operativo y congelarlo."),
    "lightweight pooling": (
        "Estabilidad", lambda v, i: (v == 0, 0), "Modo de fibras obsoleto, incompatible con varias funciones del motor."),
}


def evaluar(filas, info):
    """Agrega a cada opción: categoría, recomendado, cumple y explicación (solo las que tienen regla)."""
    for f in filas:
        regla = REGLAS.get(f["nombre"])
        f["pendiente_reinicio"] = int(f["valor"]) != int(f["en_uso"])
        if not regla:
            f.update(categoria=None, recomendado=None, cumple=None, explicacion=None)
            continue
        categoria, funcion, explicacion = regla
        cumple, recomendado = funcion(int(f["valor"]), info)
        f.update(categoria=categoria, recomendado=recomendado, cumple=bool(cumple), explicacion=explicacion)
    return filas


def validar_cambio(fila, valor):
    """Valida el nuevo valor contra el mínimo y máximo que acepta SQL Server."""
    try:
        valor = int(valor)
    except (TypeError, ValueError):
        raise ErrorConfiguracion("El valor debe ser un número entero.")
    if valor < int(fila["minimo"]) or valor > int(fila["maximo"]):
        raise ErrorConfiguracion(f"'{fila['nombre']}' acepta valores de {fila['minimo']} a {fila['maximo']}.")
    return valor


# ------------------------------------------------------------------ instancia
def leer(conn):
    filas = consultar(conn, """
        SELECT configuration_id AS id, name AS nombre, CAST(value AS BIGINT) AS valor,
               CAST(value_in_use AS BIGINT) AS en_uso, CAST(minimum AS BIGINT) AS minimo,
               CAST(maximum AS BIGINT) AS maximo, description AS descripcion,
               CAST(is_dynamic AS BIT) AS dinamica, CAST(is_advanced AS BIT) AS avanzada
        FROM sys.configurations ORDER BY name""")
    info = consultar_uno(conn, """SELECT cpu_count AS nucleos, physical_memory_kb / 1024 AS memoria_total_mb
                                  FROM sys.dm_os_sys_info""") or {}
    return evaluar(filas, info), info


def cambiar(conn, nombre, valor):
    fila = next((f for f in leer(conn)[0] if f["nombre"] == nombre), None)
    if not fila:
        raise ErrorConfiguracion("Esa opción no existe en sys.configurations.")
    valor = validar_cambio(fila, valor)
    cur = conn.cursor()
    try:
        if fila["avanzada"]:
            cur.execute("EXEC sys.sp_configure N'show advanced options', 1; RECONFIGURE;")
            while cur.nextset():
                pass
        cur.execute("EXEC sys.sp_configure ?, ?;", nombre, valor)
        while cur.nextset():
            pass
        cur.execute("RECONFIGURE;")
        while cur.nextset():
            pass
    finally:
        cur.close()
    aviso = "" if fila["dinamica"] else " Requiere reiniciar el servicio de SQL Server para aplicarse."
    return f"'{nombre}' cambió de {fila['valor']} a {valor}.{aviso}", fila["valor"]
