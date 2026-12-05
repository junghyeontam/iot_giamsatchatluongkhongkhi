-- AirGuard IoT - Base Schema (v1.0)
-- Target: SQL Server
-- Convention: UTC timestamps using DATETIME2(3)

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

-- 1. Users
CREATE TABLE dbo.Users (
    Id            INT IDENTITY(1,1) NOT NULL,
    Username      NVARCHAR(64)      NOT NULL,
    PasswordHash  VARCHAR(100)      NOT NULL,
    Role          VARCHAR(16)       NOT NULL,
    CreatedAt     DATETIME2(3)      NOT NULL CONSTRAINT DF_Users_CreatedAt DEFAULT SYSUTCDATETIME(),

    CONSTRAINT PK_Users          PRIMARY KEY CLUSTERED (Id),
    CONSTRAINT UQ_Users_Username UNIQUE (Username),
    CONSTRAINT CK_Users_Role     CHECK (Role IN ('admin', 'viewer'))
);
GO

-- 2. Devices
CREATE TABLE dbo.Devices (
    DeviceId     VARCHAR(64)   NOT NULL,
    Name         NVARCHAR(100) NOT NULL,
    Location     NVARCHAR(100) NULL,
    TokenHash    CHAR(64)      NOT NULL,
    Mode         VARCHAR(10)   NOT NULL CONSTRAINT DF_Devices_Mode        DEFAULT 'auto',
    FanOn        BIT           NOT NULL CONSTRAINT DF_Devices_FanOn       DEFAULT 0,
    WarnLevel    INT           NOT NULL CONSTRAINT DF_Devices_WarnLevel   DEFAULT 300,
    DangerLevel  INT           NOT NULL CONSTRAINT DF_Devices_DangerLevel DEFAULT 400,
    IsOnline     BIT           NOT NULL CONSTRAINT DF_Devices_IsOnline    DEFAULT 0,
    LastSeenAt   DATETIME2(3)  NULL,
    CreatedAt    DATETIME2(3)  NOT NULL CONSTRAINT DF_Devices_CreatedAt   DEFAULT SYSUTCDATETIME(),

    CONSTRAINT PK_Devices            PRIMARY KEY CLUSTERED (DeviceId),
    CONSTRAINT CK_Devices_Mode       CHECK (Mode IN ('auto', 'manual')),
    CONSTRAINT CK_Devices_Thresholds CHECK (WarnLevel > 0 AND WarnLevel < DangerLevel)
);
GO

-- 3. Telemetry
CREATE TABLE dbo.Telemetry (
    Id          BIGINT IDENTITY(1,1) NOT NULL,
    DeviceId    VARCHAR(64)          NOT NULL,
    RecordedAt  DATETIME2(3)         NOT NULL,
    GasValue    INT                  NOT NULL,
    Temp        DECIMAL(5,2)         NULL,
    Hum         DECIMAL(5,2)         NULL,
    Level       VARCHAR(16)          NOT NULL CONSTRAINT DF_Telemetry_Level DEFAULT 'normal',

    CONSTRAINT PK_Telemetry          PRIMARY KEY CLUSTERED (DeviceId, RecordedAt, Id),
    CONSTRAINT FK_Telemetry_Devices  FOREIGN KEY (DeviceId) REFERENCES dbo.Devices(DeviceId),
    CONSTRAINT CK_Telemetry_GasValue CHECK (GasValue >= 0),
    CONSTRAINT CK_Telemetry_Hum      CHECK (Hum IS NULL OR (Hum >= 0 AND Hum <= 100)),
    CONSTRAINT CK_Telemetry_Level    CHECK (Level IN ('normal', 'warning', 'danger'))
);
GO

-- 4. Alerts
CREATE TABLE dbo.Alerts (
    Id              BIGINT IDENTITY(1,1) NOT NULL,
    DeviceId        VARCHAR(64)          NOT NULL,
    Level           VARCHAR(16)          NOT NULL,
    GasValue        INT                  NOT NULL,
    TriggeredAt     DATETIME2(3)         NOT NULL CONSTRAINT DF_Alerts_TriggeredAt DEFAULT SYSUTCDATETIME(),
    ClearedAt       DATETIME2(3)         NULL,
    AcknowledgedAt  DATETIME2(3)         NULL,
    AcknowledgedBy  INT                  NULL,

    CONSTRAINT PK_Alerts          PRIMARY KEY CLUSTERED (Id),
    CONSTRAINT FK_Alerts_Devices  FOREIGN KEY (DeviceId) REFERENCES dbo.Devices(DeviceId),
    CONSTRAINT FK_Alerts_Users    FOREIGN KEY (AcknowledgedBy) REFERENCES dbo.Users(Id),
    CONSTRAINT CK_Alerts_Level    CHECK (Level IN ('warning', 'danger')),
    CONSTRAINT CK_Alerts_GasValue CHECK (GasValue >= 0)
);
GO

CREATE INDEX IX_Alerts_Open
    ON dbo.Alerts (DeviceId, TriggeredAt DESC)
    WHERE ClearedAt IS NULL;
GO

CREATE INDEX IX_Alerts_Device_TriggeredAt
    ON dbo.Alerts (DeviceId, TriggeredAt DESC);
GO

-- 5. Commands
CREATE TABLE dbo.Commands (
    Id          UNIQUEIDENTIFIER NOT NULL CONSTRAINT DF_Commands_Id        DEFAULT NEWID(),
    DeviceId    VARCHAR(64)      NOT NULL,
    IssuedBy    INT              NULL,
    Payload     NVARCHAR(500)    NOT NULL,
    Status      VARCHAR(16)      NOT NULL CONSTRAINT DF_Commands_Status    DEFAULT 'pending',
    AckPayload  NVARCHAR(500)    NULL,
    CreatedAt   DATETIME2(3)     NOT NULL CONSTRAINT DF_Commands_CreatedAt DEFAULT SYSUTCDATETIME(),
    SentAt      DATETIME2(3)     NULL,
    AckedAt     DATETIME2(3)     NULL,

    CONSTRAINT PK_Commands         PRIMARY KEY CLUSTERED (Id),
    CONSTRAINT FK_Commands_Devices FOREIGN KEY (DeviceId) REFERENCES dbo.Devices(DeviceId),
    CONSTRAINT FK_Commands_Users   FOREIGN KEY (IssuedBy) REFERENCES dbo.Users(Id),
    CONSTRAINT CK_Commands_Status  CHECK (Status IN ('pending', 'sent', 'acked', 'failed', 'timeout'))
);
GO

CREATE INDEX IX_Commands_Device_CreatedAt
    ON dbo.Commands (DeviceId, CreatedAt DESC);
GO
