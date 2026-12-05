-- AirGuard IoT - Telegram Notifications Queue (v1.0)
-- Run after db/001_schema.sql

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

CREATE TABLE dbo.Notifications (
    Id         BIGINT IDENTITY(1,1) NOT NULL,
    AlertId    BIGINT               NULL,
    DeviceId   VARCHAR(64)          NULL,
    Channel    VARCHAR(32)          NOT NULL CONSTRAINT DF_Notifications_Channel   DEFAULT 'telegram',
    Message    NVARCHAR(1000)       NOT NULL,
    Status     VARCHAR(16)          NOT NULL CONSTRAINT DF_Notifications_Status    DEFAULT 'pending',
    Attempts   INT                  NOT NULL CONSTRAINT DF_Notifications_Attempts  DEFAULT 0,
    LastError  NVARCHAR(500)        NULL,
    CreatedAt  DATETIME2(3)         NOT NULL CONSTRAINT DF_Notifications_CreatedAt DEFAULT SYSUTCDATETIME(),
    SentAt     DATETIME2(3)         NULL,

    CONSTRAINT PK_Notifications          PRIMARY KEY CLUSTERED (Id),
    CONSTRAINT FK_Notifications_Alerts   FOREIGN KEY (AlertId)  REFERENCES dbo.Alerts(Id),
    CONSTRAINT FK_Notifications_Devices  FOREIGN KEY (DeviceId) REFERENCES dbo.Devices(DeviceId),
    CONSTRAINT CK_Notifications_Channel  CHECK (Channel IN ('telegram')),
    CONSTRAINT CK_Notifications_Status   CHECK (Status IN ('pending', 'sent', 'failed')),
    CONSTRAINT CK_Notifications_Attempts CHECK (Attempts >= 0 AND Attempts <= 5)
);
GO

CREATE INDEX IX_Notifications_Pending
    ON dbo.Notifications (CreatedAt ASC)
    WHERE Status = 'pending';
GO
