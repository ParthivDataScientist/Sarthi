@echo off
rem Local Postgres: db start ^| stop ^| status ^| psql
setlocal
set "HOMEDIR=%LOCALAPPDATA%\saarthi-postgres"
set "BIN=%HOMEDIR%\pg\Library\bin"
if "%1"=="start"  "%BIN%\pg_ctl.exe" -D "%HOMEDIR%\data" -l "%HOMEDIR%\server.log" -w start & exit /b
if "%1"=="stop"   "%BIN%\pg_ctl.exe" -D "%HOMEDIR%\data" -m fast stop & exit /b
if "%1"=="status" "%BIN%\pg_ctl.exe" -D "%HOMEDIR%\data" status & exit /b
if "%1"=="psql"   "%BIN%\psql.exe" -w -h localhost -U postgres -d saarthi & exit /b
echo usage: db start ^| stop ^| status ^| psql
exit /b 1
