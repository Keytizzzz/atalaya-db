-- ============================================================
-- Atalaya DB - 06: Unidad 6 · Errores severos, trazas y predicciones
-- Índices para las búsquedas por instancia y fecha, y la aplicación
-- cliente que generó cada traza. Es seguro ejecutarlo varias veces.
-- ============================================================
USE AtalayaMeta;
GO

IF COL_LENGTH('dbo.trazas', 'aplicacion') IS NULL
    ALTER TABLE dbo.trazas ADD aplicacion NVARCHAR(256) NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_eventos_error_servidor_fecha')
    CREATE INDEX IX_eventos_error_servidor_fecha ON dbo.eventos_error(id_servidor, fecha_evento);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_trazas_servidor_fecha')
    CREATE INDEX IX_trazas_servidor_fecha ON dbo.trazas(id_servidor, fecha_evento);
GO
