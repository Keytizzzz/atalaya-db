"""Clasificación de datos sensibles (Unidad 6 · Seguridad).

Detección en dos pasos (reglas propias del equipo):

  1. POR NOMBRE de la columna (correo, telefono, rfc, curp, tarjeta, password, salario...).
  2. POR CONTENIDO: se leen hasta 50 valores de la columna y se prueban patrones
     (correo, RFC, CURP, teléfono de 10 dígitos, tarjeta válida con el algoritmo de Luhn).
     Si el 60 % o más coincide, se confirma el tipo.

  Confianza:  Alta = nombre y contenido coinciden · Media = solo el contenido · Baja = solo el nombre.

Los valores leídos NUNCA se guardan ni se muestran completos: en pantalla aparecen
enmascarados (cl*****@correo.com).

La etiqueta se aplica con T-SQL nativo de SQL Server 2019+:
    ADD SENSITIVITY CLASSIFICATION TO [esquema].[tabla].[columna]
        WITH (LABEL = 'Confidential', INFORMATION_TYPE = 'Contact Info', RANK = MEDIUM);
y queda guardada en la propia base (sys.sensitivity_classifications), visible en SSMS
y en la auditoría de SQL Server.
"""
import re

from app.core.conector import consultar

ETIQUETAS = ["Public", "General", "Confidential", "Confidential - GDPR", "Highly Confidential",
             "Highly Confidential - GDPR"]
RANGOS = ["NONE", "LOW", "MEDIUM", "HIGH", "CRITICAL"]

# tipo de información -> (regex de nombre de columna, etiqueta sugerida, rango sugerido)
TIPOS = {
    "Contact Info": (r"correo|e_?mail|telefono|tel(?:_|$)|celular|movil|phone|direccion|domicilio|address|calle|codigo_?postal|^cp$",
                     "Confidential", "MEDIUM"),
    "Name": (r"^(?:nombre_?completo|apellidos?|full_?name|last_?name|first_?name)$", "Confidential", "MEDIUM"),
    "National ID": (r"rfc|curp|(?:^|_)nss(?:_|$)|ssn|(?:^|_)ine(?:_|$)|pasaporte|passport|cedula", "Highly Confidential", "HIGH"),
    "Credit Card": (r"tarjeta|card|cvv|ccv|vencimiento_?tarjeta", "Highly Confidential", "CRITICAL"),
    "Banking": (r"clabe|cuenta_?banc|iban|swift|num(?:ero)?_?cuenta", "Highly Confidential", "HIGH"),
    "Credentials": (r"password|contrasena|contraseña|pwd|clave_?acceso|token|secret|hash", "Highly Confidential", "CRITICAL"),
    "Date Of Birth": (r"fecha_?nac|nacimiento|birth|dob", "Confidential", "MEDIUM"),
    "Financial": (r"salario|sueldo|ingreso|salary|income", "Confidential", "MEDIUM"),
    "Health": (r"diagnostico|enfermedad|alergia|tipo_?sangre|medic", "Highly Confidential", "HIGH"),
}

_CONTENIDO = {
    "Contact Info": [re.compile(r"^[\w.+\-]+@[\w\-]+\.[\w.\-]+$"), re.compile(r"^\+?\d[\d\s\-]{9,14}$")],
    "National ID": [re.compile(r"^[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}$", re.I),                        # RFC
                    re.compile(r"^[A-Z][AEIOUX][A-Z]{2}\d{6}[HM][A-Z]{5}[A-Z0-9]\d$", re.I)],     # CURP
    "Credit Card": [],      # se valida con Luhn
}
UMBRAL_CONTENIDO = 0.6


def luhn(numero):
    digitos = [int(d) for d in re.sub(r"[\s\-]", "", numero) if d.isdigit()]
    if not 13 <= len(digitos) <= 19 or len(digitos) != len(re.sub(r"[\s\-]", "", numero)):
        return False
    suma = 0
    for i, d in enumerate(reversed(digitos)):
        if i % 2 == 1:
            d *= 2
            d = d - 9 if d > 9 else d
        suma += d
    return suma % 10 == 0


def tipo_por_nombre(columna):
    nombre = columna.lower()
    for tipo, (patron, _, _) in TIPOS.items():
        if re.search(patron, nombre):
            return tipo
    return None


def tipo_por_contenido(valores):
    """Regresa (tipo, proporción) si al menos el 60 % de los valores coincide con un patrón."""
    valores = [str(v).strip() for v in valores if v is not None and str(v).strip()]
    if len(valores) < 3:
        return None, 0
    candidatos = {
        "Credit Card": sum(1 for v in valores if luhn(v)),
        "National ID": sum(1 for v in valores if any(p.match(v) for p in _CONTENIDO["National ID"])),
        "Contact Info": sum(1 for v in valores if any(p.match(v) for p in _CONTENIDO["Contact Info"])),
    }
    tipo, aciertos = max(candidatos.items(), key=lambda x: x[1])
    proporcion = aciertos / len(valores)
    return (tipo, round(proporcion, 2)) if proporcion >= UMBRAL_CONTENIDO else (None, round(proporcion, 2))


def enmascarar(valor):
    texto = str(valor)
    if "@" in texto:
        usuario, dominio = texto.split("@", 1)
        return usuario[:2] + "*" * max(3, len(usuario) - 2) + "@" + dominio
    if len(texto) <= 4:
        return "*" * len(texto)
    return texto[:2] + "*" * (len(texto) - 4) + texto[-2:]


def sugerir(columna, valores):
    """Combina nombre y contenido. Regresa None si la columna no parece sensible."""
    por_nombre = tipo_por_nombre(columna)
    por_contenido, proporcion = tipo_por_contenido(valores)
    tipo = por_contenido or por_nombre
    if not tipo:
        return None
    if por_nombre and por_contenido == por_nombre:
        confianza = "Alta"
    elif por_contenido:
        confianza = "Media"
    else:
        confianza = "Baja"
    _, etiqueta, rango = TIPOS[tipo]
    return {"tipo": tipo, "etiqueta": etiqueta, "rango": rango, "confianza": confianza,
            "por_nombre": bool(por_nombre), "coincidencia": proporcion,
            "ejemplo": enmascarar(next((v for v in valores if v), "")) if valores else ""}


def sentencia_clasificar(esquema, tabla, columna, etiqueta, tipo, rango):
    if etiqueta not in ETIQUETAS:
        raise ValueError("Etiqueta no válida.")
    if tipo not in TIPOS:
        raise ValueError("Tipo de información no válido.")
    if rango not in RANGOS:
        raise ValueError("Rango no válido.")
    return (f"ADD SENSITIVITY CLASSIFICATION TO {_q(esquema)}.{_q(tabla)}.{_q(columna)} "
            f"WITH (LABEL = {_s(etiqueta)}, INFORMATION_TYPE = {_s(tipo)}, RANK = {rango});")


def sentencia_quitar(esquema, tabla, columna):
    return f"DROP SENSITIVITY CLASSIFICATION FROM {_q(esquema)}.{_q(tabla)}.{_q(columna)};"


def _q(nombre):
    return "[" + nombre.replace("]", "]]") + "]"


def _s(texto):
    return "'" + texto.replace("'", "''") + "'"


# ------------------------------------------------------------------ instancia
def _en_bd(conn, bd, sql):
    return consultar(conn, f"EXEC {_q(bd)}.sys.sp_executesql N'{sql.replace(chr(39), chr(39) * 2)}'")


def bases(conn, excluidas=()):
    return [f["name"] for f in consultar(conn, """
        SELECT name FROM sys.databases WHERE database_id > 4 AND source_database_id IS NULL
          AND state_desc = 'ONLINE' AND name <> 'AtalayaMeta' ORDER BY name""") if f["name"] not in set(excluidas)]


def detectar(conn, bd, limite_columnas=300):
    columnas = _en_bd(conn, bd, f"""
        SELECT TOP ({int(limite_columnas)}) s.name AS esquema, t.name AS tabla, c.name AS columna,
               ty.name AS tipo_dato
        FROM sys.columns c JOIN sys.tables t ON t.object_id = c.object_id
        JOIN sys.schemas s ON s.schema_id = t.schema_id JOIN sys.types ty ON ty.user_type_id = c.user_type_id
        WHERE t.is_ms_shipped = 0
          AND ty.name IN ('char', 'varchar', 'nchar', 'nvarchar', 'text', 'ntext', 'date', 'datetime', 'datetime2',
                          'decimal', 'money', 'bigint', 'int')
        ORDER BY s.name, t.name, c.column_id""")
    hallazgos = []
    for c in columnas:
        texto = c["tipo_dato"] in ("char", "varchar", "nchar", "nvarchar", "text", "ntext")
        if not texto and not tipo_por_nombre(c["columna"]):
            continue                    # números y fechas solo se proponen por su nombre
        valores = []
        if texto:
            tabla = f"{_q(c['esquema'])}.{_q(c['tabla'])}"
            col = _q(c["columna"])
            valores = [f["v"] for f in _en_bd(conn, bd,
                       f"SELECT TOP 50 CAST({col} AS NVARCHAR(200)) AS v FROM {tabla} WITH (NOLOCK) WHERE {col} IS NOT NULL")]
        s = sugerir(c["columna"], valores)
        if s:
            hallazgos.append({**c, **s})
    return hallazgos


def existentes(conn, bd):
    return _en_bd(conn, bd, """
        SELECT SCHEMA_NAME(o.schema_id) AS esquema, o.name AS tabla, c.name AS columna,
               CAST(sc.label AS NVARCHAR(128)) AS etiqueta, CAST(sc.information_type AS NVARCHAR(128)) AS tipo,
               sc.rank_desc AS rango
        FROM sys.sensitivity_classifications sc
        JOIN sys.objects o ON o.object_id = sc.major_id
        JOIN sys.columns c ON c.object_id = sc.major_id AND c.column_id = sc.minor_id
        ORDER BY o.name, c.name""")


def ejecutar_en_bd(conn, bd, sentencia):
    cur = conn.cursor()
    try:
        cur.execute(f"EXEC {_q(bd)}.sys.sp_executesql N'{sentencia.replace(chr(39), chr(39) * 2)}'")
        while cur.nextset():
            pass
    finally:
        cur.close()
