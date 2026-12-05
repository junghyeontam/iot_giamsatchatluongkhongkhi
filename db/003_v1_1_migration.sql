-- AirGuard IoT - Migration v1.1 (Section 12 of spec.md)
-- Run after db/001_schema.sql and db/002_telegram.sql

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- Them cau hinh nguong theo phien ban
IF COL_LENGTH('dbo.Devices', 'ConfigVersion') IS NULL
BEGIN
    ALTER TABLE dbo.Devices ADD
        ConfigVersion         INT NOT NULL CONSTRAINT DF_Devices_ConfigVersion DEFAULT 1,
        ConfigAppliedVersion  INT NULL,
        CONSTRAINT CK_Devices_ConfigVersion        CHECK (ConfigVersion >= 1),
        CONSTRAINT CK_Devices_ConfigAppliedVersion CHECK (ConfigAppliedVersion IS NULL OR ConfigAppliedVersion >= 0);
END
GO

-- Them thoi diem nhac lai thong bao danger
IF COL_LENGTH('dbo.Alerts', 'NotifiedAt') IS NULL
BEGIN
    ALTER TABLE dbo.Alerts ADD NotifiedAt DATETIME2(3) NULL;
END
GO

-- Chi muc cho lenh dang cho
IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes
    WHERE name = 'IX_Commands_Pending'
      AND object_id = OBJECT_ID('dbo.Commands')
)
BEGIN
    CREATE INDEX IX_Commands_Pending ON dbo.Commands (DeviceId, Status);
END
GO
