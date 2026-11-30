@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
echo ==========================================
echo Local Disk Analyzer - Windows EXE Builder
echo ==========================================
echo.

rem ---------------------------------------------------------------------------
rem 1. Reuse an existing virtual environment when it is usable, so the script
rem    still works on a machine whose only Python lives inside .venv.
rem ---------------------------------------------------------------------------
set "PYEXE="
set "NEEDVENV=1"

if not exist ".venv\Scripts\python.exe" goto :find_interpreter
".venv\Scripts\python.exe" -c "import sys, sysconfig; sys.exit(0 if sysconfig.get_platform().startswith('win') and sys.maxsize > 2**32 else 1)" >nul 2>nul
if errorlevel 1 echo [WARN] Existing .venv is not a usable 64-bit Windows Python; it will be rebuilt.
if not errorlevel 1 set "NEEDVENV="

if not defined NEEDVENV echo [INFO] Reusing the existing .venv
if not defined NEEDVENV goto :venv_ready

rem ---------------------------------------------------------------------------
rem 2. Locate an interpreter. The project targets Python 3.11 x64, but any
rem    Python 3 that PyInstaller supports will build it, so fall back rather
rem    than hard-failing on 3.11. :try_interp accepts only a native Windows
rem    CPython, which rules out MSYS2/Cygwin builds (they report a mingw
rem    platform and produce a broken bundle) and the Microsoft Store
rem    "python.exe" alias (it never runs Python at all).
rem ---------------------------------------------------------------------------
:find_interpreter
call :try_interp "py -3.11"
call :try_interp "py -3"
for /f "delims=" %%I in ('where python 2^>nul') do (
  if not defined PYEXE echo %%I| findstr /i "WindowsApps" >nul || call :try_python "%%I"
)

if not defined PYEXE goto :no_python

echo [INFO] Interpreter: !PYEXE!
!PYEXE! -c "import sys, sysconfig; print('[INFO] Python', sys.version.split()[0], '-', sysconfig.get_platform())"

echo [INFO] Creating .venv ...
!PYEXE! -m venv .venv
if errorlevel 1 goto :error

:venv_ready
call ".venv\Scripts\activate.bat"
if errorlevel 1 goto :error

rem A venv created by another tool (uv, or "python -m venv --without-pip") may
rem contain no pip at all. ensurepip installs it from the bundled wheels offline.
python -m pip --version >nul 2>nul
if errorlevel 1 echo [INFO] pip is missing from .venv; bootstrapping it ...
if errorlevel 1 python -m ensurepip --upgrade
if errorlevel 1 goto :error

rem Optional step: never fail the build just because pip cannot reach an index.
echo [INFO] Upgrading pip ...
python -m pip install --upgrade pip
if errorlevel 1 echo [WARN] Could not upgrade pip; continuing with the installed version.

echo [INFO] Installing requirements ...
python -m pip install -r requirements.txt
if errorlevel 1 goto :pip_failed

echo [INFO] Building EXE ...
python -m PyInstaller --clean --noconfirm LocalDiskAnalyzer.spec
if errorlevel 1 goto :error

rem ---------------------------------------------------------------------------
rem [新增：本地识别数据库] 先用 JSON + 种子数据重建识别库并校验，再随 EXE 分发。
rem 构建失败或校验不过都只警告、不中断打包：运行时对不安全规则会自动降级，
rem 而且旧库仍然可用（构建是"先写临时库再原子替换"，不会破坏旧库）。
rem ---------------------------------------------------------------------------
echo [INFO] Building the local recognition database ...
python software_db.py --build
if errorlevel 1 echo [WARN] Could not build software_database.db; the old copy (if any) will be shipped.

echo [INFO] Validating the recognition database ...
python software_db.py --validate
if errorlevel 1 echo [WARN] Database validation reported problems (see above). Unsafe rules are downgraded to protected at runtime.

rem ---------------------------------------------------------------------------
rem 本次迭代：把外置规则文件放到 EXE 同级目录。EXE 运行时优先读取同级
rem software_rules.json，用户改完规则无需重新编译；只有同级文件缺失时才会
rem 回落到 EXE 内置的默认副本。
rem ---------------------------------------------------------------------------
echo [INFO] Copying software_rules.json next to the EXE ...
copy /y "software_rules.json" "dist\software_rules.json" >nul
if errorlevel 1 echo [WARN] Could not copy software_rules.json to dist; the EXE will use its built-in copy.

echo [INFO] Copying software_database.db next to the EXE ...
copy /y "software_database.db" "dist\software_database.db" >nul
if errorlevel 1 echo [WARN] Could not copy software_database.db to dist; the EXE will use its built-in copy.

rem 用户自定义规则独立保存，升级不会覆盖；不存在时给一个空模板。
if not exist "dist\user_rules.json" (
  echo {"schema_version": 1, "meta": {"description": "本地自定义识别规则（用户维护，升级不会覆盖）"}, "protect_patterns": [], "rules": []} > "dist\user_rules.json"
)

echo.
echo [SUCCESS] Build finished: dist\LocalDiskAnalyzer.exe
echo Portable layout: dist\LocalDiskAnalyzer.exe + dist\software_rules.json + dist\software_database.db + dist\user_rules.json
echo The EXE requests administrator rights; Windows UAC will ask on first launch.
pause
exit /b 0

:no_python
echo [ERROR] No usable native Windows Python 3 was found.
echo.
echo         Install Python 3.11 x64 from:
echo             https://www.python.org/downloads/windows/
echo         During setup, tick "Add python.exe to PATH" and the "py launcher".
echo         Then run this script again.
echo.
echo         Note: an MSYS2/Cygwin Python, and the Microsoft Store "python.exe"
echo         alias, cannot be used to build this EXE.
pause
exit /b 1

:pip_failed
echo.
echo [HINT] If pip cannot reach pypi.org from this network, point it at a mirror
echo        and run this script again, for example:
echo            set PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
echo.
pause
exit /b 1

:error
echo.
echo [ERROR] Build failed. Read the messages above.
pause
exit /b 1

rem ---------------------------------------------------------------------------
rem :try_interp ^<command^> - set PYEXE when <command> is a 64-bit Windows CPython.
rem   Used for launcher forms such as "py -3.11", where the command carries its
rem   own arguments and must therefore be run unquoted.
rem ---------------------------------------------------------------------------
:try_interp
%~1 -c "import sys, sysconfig; sys.exit(0 if sysconfig.get_platform().startswith('win') and sys.maxsize > 2**32 else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PYEXE=%~1"
exit /b 0

rem ---------------------------------------------------------------------------
rem :try_python ^<path^> - same probe for a full interpreter path from PATH.
rem   The path is kept quoted, otherwise a Python installed under a name with a
rem   space (e.g. C:\Program Files\Python311\python.exe) fails the probe and is
rem   silently skipped.
rem ---------------------------------------------------------------------------
:try_python
"%~1" -c "import sys, sysconfig; sys.exit(0 if sysconfig.get_platform().startswith('win') and sys.maxsize > 2**32 else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PYEXE="%~1""
exit /b 0