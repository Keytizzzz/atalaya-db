-- ============================================================
-- Atalaya DB - 05: Unidad 5 · Respaldo y recuperación
-- Amplía la bitácora operaciones_respaldo (creada en 02_tablas.sql).
-- Estados: EN_PROCESO / EXITOSO / ERROR
-- Es seguro ejecutarlo varias veces.
-- ============================================================
USE AtalayaMeta;
GO

IF COL_LENGTH('dbo.operaciones_respaldo', 'tamano_mb') IS NULL
    ALTER TABLE dbo.operaciones_respaldo ADD tamano_mb DECIMAL(18,2) NULL;
-- Mensaje de resultado (o detalle de la limpieza: archivos borrados)
IF COL_LENGTH('dbo.operaciones_respaldo', 'detalle') IS NULL
    ALTER TABLE dbo.operaciones_respaldo ADD detalle NVARCHAR(MAX) NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_operaciones_respaldo_servidor_fecha')
    CREATE INDEX IX_operaciones_respaldo_servidor_fecha ON dbo.operaciones_respaldo(id_servidor, fecha_solicitud);
GO
