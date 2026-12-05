-- AirGuard IoT - Migration v1.3 (DHT11 temp/hum thresholds + manual buzzer control)
-- Run after db/004_mq2_migration.sql

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- 1. Add BuzzerOn + DHT11 temperature/humidity thresholds to dbo.Devices
IF COL_LENGTH('dbo.Devices', 'BuzzerOn') IS NULL
BEGIN
    ALTER TABLE dbo.Devices ADD
        BuzzerOn        BIT          NOT NULL CONSTRAINT DF_Devices_BuzzerOn        DEFAULT 0,
        TempWarnLevel   DECIMAL(5,2) NOT NULL CONSTRAINT DF_Devices_TempWarnLevel   DEFAULT 35.00,
        TempDangerLevel DECIMAL(5,2) NOT NULL CONSTRAINT DF_Devices_TempDangerLevel DEFAULT 45.00,
        HumWarnLevel    DECIMAL(5,2) NOT NULL CONSTRAINT DF_Devices_HumWarnLevel    DEFAULT 85.00,
        HumDangerLevel  DECIMAL(5,2) NOT NULL CONSTRAINT DF_Devices_HumDangerLevel  DEFAULT 95.00,
        CONSTRAINT CK_Devices_TempThresholds CHECK (TempWarnLevel > 0 AND TempWarnLevel < TempDangerLevel),
        CONSTRAINT CK_Devices_HumThresholds  CHECK (HumWarnLevel > 0 AND HumWarnLevel < HumDangerLevel AND HumDangerLevel <= 100);
END
GO

-- 2. Expand CK_Alerts_SensorType to allow DHT11 ('temp', 'hum') and multi-sensor alerts
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_Alerts_SensorType' AND parent_object_id = OBJECT_ID('dbo.Alerts'))
BEGIN
    ALTER TABLE dbo.Alerts DROP CONSTRAINT CK_Alerts_SensorType;
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_Alerts_SensorType' AND parent_object_id = OBJECT_ID('dbo.Alerts'))
BEGIN
    ALTER TABLE dbo.Alerts ADD CONSTRAINT CK_Alerts_SensorType
        CHECK (SensorType IN ('mq135', 'mq2', 'temp', 'hum', 'both', 'multi'));
END
GO
