-- AssetForge's own database and login on an existing SQL Server. Run once as an administrator, with a real password:
--   sqlcmd -S <server> -U sa -C -b -i scripts/db/create_assetforge_db.sql
-- It touches no other database. Safe to run again: it then only sets the password.
-- Case-sensitive collation: names and ids can differ only by case. Row versions: readers never block writers.
SET NOCOUNT ON;
IF DB_ID(N'AssetForge') IS NULL
BEGIN
  CREATE DATABASE [AssetForge] COLLATE Latin1_General_100_CS_AS_SC;
  ALTER DATABASE [AssetForge] SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE;
END
GO
IF SUSER_ID(N'assetforge') IS NULL CREATE LOGIN [assetforge] WITH PASSWORD = N'CHANGE-THIS-PASSWORD', DEFAULT_DATABASE = [AssetForge], CHECK_EXPIRATION = OFF;
ELSE ALTER LOGIN [assetforge] WITH PASSWORD = N'CHANGE-THIS-PASSWORD';
GO
USE [AssetForge];
GO
IF USER_ID(N'assetforge') IS NULL CREATE USER [assetforge] FOR LOGIN [assetforge];
ALTER ROLE [db_owner] ADD MEMBER [assetforge];
GO
