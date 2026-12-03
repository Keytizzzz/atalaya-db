# Atalaya DB 🗼

Suite web para la **administración y el monitoreo de instancias de SQL Server**.
Es el proyecto integrador de la materia *Administración de Bases de Datos* (Ingeniería en Sistemas Computacionales)
y toma como modelo funcional la plataforma AI-DBA.

| | |
|---|---|
| **Lenguaje** | Python 3.12 |
| **Framework web** | Flask (un *blueprint* por módulo) |
| **Motor monitoreado** | SQL Server 2022 Developer (2 instancias en Docker) |
| **Conexión** | pyodbc + ODBC Driver 18 for SQL Server |
| **Seguridad** | bcrypt (contraseñas de usuarios), Fernet/AES (credenciales de servidores) |
| **Interfaz** | Jinja2 + Bootstrap 5 + Chart.js |

---

## 1. Requisitos previos

| Programa | Descarga |
|---|---|
| Python 3.12 o superior | https://www.python.org/downloads/ (marca *Add Python to PATH*) |
| Docker Desktop | https://www.docker.com/products/docker-desktop/ |
| ODBC Driver 18 for SQL Server | https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server |
| Git | https://git-scm.com/ |
| (Opcional) SSMS o Azure Data Studio | para revisar las bases de datos a mano |

> Cada instancia de SQL Server necesita unos **2 GB de RAM**. Con 8 GB en la computadora alcanza para las dos.
> En Mac con chip Apple (M1/M2/M3), activa en Docker Desktop: *Settings → General → Use Rosetta for x86/amd64 emulation*.

## 2. Instalación

```bash
# 1. Clonar el repositorio
git clone https://github.com/<usuario>/atalaya-db.git
cd atalaya-db

# 2. Entorno virtual de Python
py -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Mac / Linux

# 3. Dependencias
py -m pip install -r requirements.txt

# 4. Configuración
copy .env.example .env         # Windows   (cp .env.example .env en Mac/Linux)
py scripts/generar_claves.py
#   -> pega SECRET_KEY y FERNET_KEY en el archivo .env

# 5. Levantar las 2 instancias de SQL Server
docker compose up -d

# 6. Crear AtalayaMeta, la BD de demostración y el usuario administrador
py scripts/inicializar.py

# 7. Ejecutar
py run.py
```

Abrir **http://127.0.0.1:5000** e iniciar sesión con el administrador definido en `.env`
(por defecto `admin@atalaya.local` / `Admin123!`).

## 3. Enrolar las instancias de prueba

En **Servidores → Enrolar servidor** registra:

| Alias | Dirección | Puerto | Plataforma | Usuario | Contraseña |
|---|---|---|---|---|---|
| SQL Uno | localhost | 1433 | Contenedor | sa | la de `SA_PASSWORD` |
| SQL Dos | localhost | 1434 | Contenedor | sa | la de `SA_PASSWORD` |

Deja activadas *Cifrar la conexión* y *Confiar en el certificado del servidor*.

## 4. Módulos

| Unidad | Módulo | Qué hace |
|---|---|---|
| U1 | Panel general / Overview | Indicadores, accesos rápidos, recientes y favoritos, ficha del servidor, Health Score, etiquetas, gráficas de datos vs log y CPU |
| U2 | Acceso y enrolamiento | Login, registro, recuperar contraseña, enrolar/editar servidores con prueba de conexión real |
| U3 | Bases de datos | Modelo de recuperación, estado, tamaño, memoria, CPU, IO Stall; copiar, snapshot, mover archivos, excluir del monitoreo |
| U3 | Planeación de capacidad | CPU, memoria y almacenamiento (disponible / en uso / ideal) con semáforo; latencias; proyección de crecimiento por regresión lineal |
| U4 | Consultas optimizadas | Analiza procedimientos y la caché de planes con reglas heurísticas (SELECT *, funciones en filtros, LIKE '%…', índices faltantes, escaneos, conversiones implícitas, estadísticas viejas) y estima el % de mejora |
| U4 | Configuración | sys.configurations comparada contra buenas prácticas (memoria, paralelismo, respaldos, seguridad); cambios con sp_configure |
| U4 | Desempeño | Esperas principales con explicación, consultas más pesadas, sesiones activas, bloqueos con head blocker y KILL |
| U4 | Recomendaciones | Chequeos de buenas prácticas por base e instancia con explicación y script; los cambios seguros se aplican con un clic |
| U5 | Respaldo y recuperación | Pestañas Activas / Historial / Insight; respaldos completos, diferenciales y de log con compresión, copy only, truncado de log y cifrado AES-256; restauración con cadena automática; limpieza de respaldos antiguos |
| U6 | Errores severos | Errores del log de SQL Server por instancia (origen, número, severidad, fecha, mensaje) con búsqueda y filtros; los de severidad ≥ 17 generan notificación |
| U6 | Análisis de trazas | Sesión de Extended Events que captura lotes, RPC, errores y cambios de esquema, correlacionados con los objetos de la base |
| U6 | Alertas | Reglas de umbral configurables (CPU, disco, Health Score, errores, servidor caído) evaluadas tras cada muestra; notificación al disparar y al normalizarse |
| U6 | Clasificación de datos | Detección de columnas sensibles por nombre y contenido (con enmascaramiento) y etiquetado con ADD SENSITIVITY CLASSIFICATION |
| Extra | Documentación | Diccionario de datos automático, diagrama entidad-relación, descripciones MS_Description editables y descarga en Markdown |
| U6 | Advertencias y predicciones | Regresión lineal de disco, errores y CPU con semáforo |
| U6 | Control de acceso | Usuarios, roles, expiración, habilitar/deshabilitar, restablecer contraseña, checklist de servidores, panel de credenciales y bitácora de actividad (exportable a CSV) |

### Cómo agregar un módulo nuevo

1. Crea `app/modulos/<clave>/routes.py` con `bp = Blueprint("<clave>", ...)` y una vista llamada `principal`.
   `<clave>` es la misma que aparece en `app/menu.py`. La aplicación lo registra sola y el ícono del menú deja de decir "pronto".
2. Pon la lógica en `app/servicios/`, las vistas en `app/templates/<carpeta>/` y las pruebas en `tests/`.
3. Si tu módulo debe ejecutarse después de cada muestra del recolector, registra una función en
   `app.extensions["atalaya_post_muestra"]` desde tu blueprint (ver `app/modulos/alertas/routes.py`).
4. Si necesitas tablas o columnas nuevas, crea `database/0N_<nombre>.sql` (idempotente) y vuelve a correr `py scripts/inicializar.py`.

Así cada integrante trabaja en sus propios archivos y no hay conflictos al unir las ramas.

> Después de hacer `git pull` con módulos nuevos, ejecuta otra vez `py scripts/inicializar.py`: aplica los scripts
> `database/04_*.sql`, `05_*.sql`, … sin borrar los datos existentes.

## 5. Logo

Coloca tus imágenes en `app/static/img/` y reinicia la app:

| Archivo | Dónde aparece | Recomendación |
|---|---|---|
| `logo.png` | Barra superior y pantalla de inicio de sesión | Horizontal, fondo transparente, ~400×100 px |
| `logo-icono.png` | Esquina del menú de íconos y pestaña del navegador | Cuadrado, ~128×128 px |

Si no existen, se muestra el texto "Atalaya DB" y la letra "A".

## 6. Estructura del proyecto

```
atalaya-db/
├── run.py, config.py, requirements.txt, docker-compose.yml, .env.example
├── app/
│   ├── core/          conexión a AtalayaMeta, conector a instancias, seguridad, decoradores, bitácora
│   ├── modulos/       un blueprint por módulo del menú (auth, inicio, servidores, ...)
│   ├── servicios/     lógica de negocio: health score, recolector, consultas de catálogo (DMV)
│   ├── templates/     vistas HTML
│   └── static/        css / js / imágenes
├── database/          scripts SQL de AtalayaMeta + BD de demostración
├── scripts/           inicialización y generación de claves
├── docs/              diagramas, manuales, bitácora de pruebas, capturas
└── tests/             pruebas automáticas
```

## 7. Comandos útiles

```bash
docker compose ps              # ver estado de las instancias
docker compose stop            # apagar (conserva los datos)
docker compose down -v         # borrar TODO (contenedores y datos)
py -m unittest discover tests   # correr pruebas
```

## 8. Problemas comunes

| Mensaje | Solución |
|---|---|
| `No se encontró el driver ODBC` | Instala *ODBC Driver 18 for SQL Server* y revisa `ODBC_DRIVER` en `.env`. |
| `No se pudo alcanzar el servidor` | `docker compose ps` — los contenedores deben decir *running*. Espera ~30 s tras encenderlos. |
| `Falta FERNET_KEY` | Ejecuta `py scripts/generar_claves.py` y pega las claves en `.env`. |
| El contenedor se apaga solo | La contraseña `SA_PASSWORD` no cumple la política (mayúscula, minúscula, número y símbolo). |

## 9. Equipo

| Integrante | Rol |
|---|---|
| Ortiz Moreno Keyla Denisse | Arquitectura y backend (U1, U2, U3; U4: consultas optimizadas, configuración y recomendaciones) |
| Gómez Enciso Landon Donovan | Interfaz y monitoreo (U4: desempeño; U6: errores severos, trazas, alertas, advertencias y predicciones) |
| Lizárraga Figueroa Samantha | Seguridad, pruebas y documentación (U5: respaldos; U6: control de acceso y clasificación de datos; documentación) |
