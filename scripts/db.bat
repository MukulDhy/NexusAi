@echo off
rem Provides PostgreSQL + pgvector on localhost:55432. Usage: scripts\db.bat start^|stop
rem Order: your own NEXUS_DATABASE_URL, whatever already listens on 55432, Docker,
rem then a private PostgreSQL in %USERPROFILE%\nexus-pg (no admin rights needed).
setlocal
cd /d "%~dp0.."
set "PGHOME=%USERPROFILE%\nexus-pg"
set "PGBIN=%PGHOME%\env\Library\bin"
set "PGDATA=%PGHOME%\data"
set "PGPASSWORD=nexus_dev_password"

if /i "%~1"=="stop" goto stop
if /i not "%~1"=="start" (echo Usage: scripts\db.bat start^|stop & exit /b 1)

findstr /b /c:"NEXUS_DATABASE_URL=" .env backend\.env >nul 2>&1 && (echo Using the database set in NEXUS_DATABASE_URL. & exit /b 0)
if exist "%PGDATA%\PG_VERSION" goto run
netstat -ano | findstr /r /c:":55432 .*LISTENING" >nul && (echo Database already listening on port 55432. & exit /b 0)
docker info >nul 2>&1 && (docker compose up -d --wait db & exit /b)
if exist "%PGBIN%\initdb.exe" goto init

echo Docker is not running and no database is set up.
echo This downloads micromamba, PostgreSQL 16 and pgvector from conda-forge into %PGHOME%.
set "ANSWER=n"
set /p "ANSWER=Install it now? [y/N] "
if /i not "%ANSWER%"=="y" (echo Cancelled. Start Docker, or set NEXUS_DATABASE_URL in .env. & exit /b 1)

if not exist "%PGHOME%\mm" mkdir "%PGHOME%\mm"
curl.exe -sSfL https://micro.mamba.pm/api/micromamba/win-64/latest -o "%PGHOME%\mm\mm.tar.bz2" || exit /b 1
"%SystemRoot%\System32\tar.exe" -xjf "%PGHOME%\mm\mm.tar.bz2" -C "%PGHOME%\mm" Library/bin/micromamba.exe || exit /b 1
set "MAMBA_ROOT_PREFIX=%PGHOME%\root"
"%PGHOME%\mm\Library\bin\micromamba.exe" create -y -p "%PGHOME%\env" --override-channels -c conda-forge postgresql=16 pgvector || exit /b 1

:init
echo Creating the database cluster...
> "%PGHOME%\pw.txt" echo %PGPASSWORD%
"%PGBIN%\initdb.exe" -D "%PGDATA%" -U nexus --pwfile="%PGHOME%\pw.txt" -A scram-sha-256 -E UTF8 --locale=C || exit /b 1
del "%PGHOME%\pw.txt"

:run
"%PGBIN%\pg_ctl.exe" -D "%PGDATA%" status >nul 2>&1 && goto databases
"%PGBIN%\pg_ctl.exe" -D "%PGDATA%" -l "%PGHOME%\postgres.log" -o "-p 55432 -h 127.0.0.1" -w start || (echo See %PGHOME%\postgres.log & exit /b 1)

:databases
for %%D in (nexus nexus_demo nexus_test) do call :ensure %%D || exit /b 1
echo Private PostgreSQL is ready on localhost:55432.
exit /b 0

:ensure
set "FOUND="
for /f %%R in ('""%PGBIN%\psql.exe" -h 127.0.0.1 -p 55432 -U nexus -d postgres -tAc "select 1 from pg_database where datname='%1'""') do set "FOUND=1"
if not defined FOUND "%PGBIN%\createdb.exe" -h 127.0.0.1 -p 55432 -U nexus %1 || exit /b 1
"%PGBIN%\psql.exe" -h 127.0.0.1 -p 55432 -U nexus -d %1 -qc "CREATE EXTENSION IF NOT EXISTS vector" || exit /b 1
exit /b 0

:stop
if exist "%PGDATA%\PG_VERSION" ("%PGBIN%\pg_ctl.exe" -D "%PGDATA%" stop) else (docker compose stop db)
