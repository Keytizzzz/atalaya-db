-- ============================================================
-- Atalaya DB - 07: Unidad 6 · Alertas por reglas de umbral
--   reglas_alerta     reglas configurables (métrica, operador, umbral)
--   alertas_activas   alertas que se están cumpliendo ahora mismo
--   alertas_historial cada vez que una regla se disparó y cuándo se normalizó
-- Es seguro ejecutarlo varias veces.
-- ============================================================
USE AtalayaMeta;
GO

IF OBJECT_ID('dbo.reglas_alerta') IS NULL
CREATE TABLE dbo.reglas_alerta (
    id_regla        INT IDENTITY PRIMARY KEY,
    nombre          NVARCHAR(100) NOT NULL,
    id_servidor     INT NULL REFERENCES dbo.servidores(id_servidor) ON DELETE CASCADE,  -- NULL = todos
    metrica         NVARCHAR(40)  NOT NULL,      -- cpu / disco_libre_pct / health_score / errores_severos_1h / sin_respuesta
    operador        NVARCHAR(2)   NOT NULL,      -- > / <
    umbral          DECIMAL(18,2) NOT NULL,
    severidad       NVARCHAR(10)  NOT NULL DEFAULT 'warning',   -- warning / danger
    activa          BIT NOT NULL DEFAULT 1,
    creada_por      INT NULL REFERENCES dbo.usuarios(id_usuario),
    fecha_creacion  DATETIME2 NOT NULL DEFAULT SYSDATETIME()
);
GO

IF OBJECT_ID('dbo.alertas_activas') IS NULL
CREATE TABLE dbo.alertas_activas (
    id_regla        INT NOT NULL REFERENCES dbo.reglas_alerta(id_regla) ON DELETE CASCADE,
    id_servidor     INT NOT NULL,      -- sin llave foránea: SQL Server no permite dos caminos de borrado en cascada
    desde           DATETIME2 NOT NULL DEFAULT SYSDATETIME(),
    ultimo_valor    DECIMAL(18,2) NULL,
    id_historial    BIGINT NULL,
    PRIMARY KEY (id_regla, id_servidor)
);
GO

IF OBJECT_ID('dbo.alertas_historial') IS NULL
CREATE TABLE dbo.alertas_historial (
    id_historial    BIGINT IDENTITY PRIMARY KEY,
    id_regla        INT NOT NULL REFERENCES dbo.reglas_alerta(id_regla) ON DELETE CASCADE,
    id_servidor     INT NOT NULL,
    fecha_inicio    DATETIME2 NOT NULL DEFAULT SYSDATETIME(),
    fecha_fin       DATETIME2 NULL,
    valor           DECIMAL(18,2) NULL,
    mensaje         NVARCHAR(500) NULL
);
GO

-- Reglas iniciales (solo si la tabla está vacía)
IF NOT EXISTS (SELECT 1 FROM dbo.reglas_alerta)
    INSERT INTO dbo.reglas_alerta (nombre, metrica, operador, umbral, severidad) VALUES
        (N'CPU de SQL Server alto',          'cpu',                '>', 85, 'danger'),
        (N'Poco espacio libre en disco',     'disco_libre_pct',    '<', 15, 'danger'),
        (N'Health Score en zona crítica',    'health_score',       '<', 50, 'warning'),
        (N'Errores severos en la última hora','errores_severos_1h','>', 0,  'warning'),
        (N'Servidor sin respuesta',          'sin_respuesta',      '>', 0,  'danger');
GO
