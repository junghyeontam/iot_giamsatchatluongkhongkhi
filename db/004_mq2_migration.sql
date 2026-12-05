-- AirGuard IoT - Migration v1.2 (MQ-2 flammable gas leak sensor support)
-- Run after db/003_v1_1_migration.sql

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- 1. Add MQ-2 thresholds to dbo.Devices
IF COL_LENGTH('dbo.Devices', 'Mq2WarnLevel') IS NULL
BEGIN
    ALTER TABLE dbo.Devices ADD
        Mq2WarnLevel    INT NOT NULL CONSTRAINT DF_Devices_Mq2WarnLevel   DEFAULT 300,
        Mq2DangerLevel  INT NOT NULL CONSTRAINT DF_Devices_Mq2DangerLevel DEFAULT 500,
        CONSTRAINT CK_Devices_Mq2Thresholds CHECK (Mq2WarnLevel > 0 AND Mq2WarnLevel < Mq2DangerLevel);
END
GO

-- 2. Add Mq2Value to dbo.Telemetry
IF COL_LENGTH('dbo.Telemetry', 'Mq2Value') IS NULL
BEGIN
    ALTER TABLE dbo.Telemetry ADD
        Mq2Value INT NULL,
        CONSTRAINT CK_Telemetry_Mq2Value CHECK (Mq2Value IS NULL OR Mq2Value >= 0);
END
GO

-- 3. Add SensorType and Mq2Value to dbo.Alerts
IF COL_LENGTH('dbo.Alerts', 'SensorType') IS NULL
BEGIN
    ALTER TABLE dbo.Alerts ADD
        SensorType VARCHAR(16) NOT NULL CONSTRAINT DF_Alerts_SensorType DEFAULT 'mq135',
        Mq2Value   INT         NULL,
        CONSTRAINT CK_Alerts_SensorType CHECK (SensorType IN ('mq135', 'mq2', 'both')),
        CONSTRAINT CK_Alerts_Mq2Value   CHECK (Mq2Value IS NULL OR Mq2Value >= 0);
END
GO
