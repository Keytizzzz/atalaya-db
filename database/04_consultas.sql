-- ============================================================
-- Atalaya DB - 04: Unidad 4 · Consultas optimizadas
-- Amplía la tabla analisis_consultas (creada en 02_tablas.sql)
-- con las métricas de la caché de planes y el detalle del análisis.
-- Es seguro ejecutarlo varias veces.
-- ============================================================
USE AtalayaMeta;
GO

IF COL_LENGTH('dbo.analisis_consultas', 'tipo_objeto') IS NULL
    ALTER TABLE dbo.analisis_consultas ADD tipo_objeto NVARCHAR(60) NULL;
IF COL_LENGTH('dbo.analisis_consultas', 'ejecuciones') IS NULL
    ALTER TABLE dbo.analisis_consultas ADD ejecuciones BIGINT NULL;
IF COL_LENGTH('dbo.analisis_consultas', 'cpu_ms') IS NULL
    ALTER TABLE dbo.analisis_consultas ADD cpu_ms BIGINT NULL;
IF COL_LENGTH('dbo.analisis_consultas', 'lecturas') IS NULL
    ALTER TABLE dbo.analisis_consultas ADD lecturas BIGINT NULL;
-- JSON con los índices sugeridos y las tablas con estadísticas viejas
IF COL_LENGTH('dbo.analisis_consultas', 'detalle_json') IS NULL
    ALTER TABLE dbo.analisis_consultas ADD detalle_json NVARCHAR(MAX) NULL;
IF COL_LENGTH('dbo.analisis_consultas', 'analizado_por') IS NULL
    ALTER TABLE dbo.analisis_consultas ADD analizado_por INT NULL REFERENCES dbo.usuarios(id_usuario);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_analisis_consultas_servidor_fecha')
    CREATE INDEX IX_analisis_consultas_servidor_fecha ON dbo.analisis_consultas(id_servidor, fecha_analisis);
GO
