@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYCMD="
for %%V in (314 313 312 311 310) do if not defined PYCMD if exist "%LocalAppData%\Programs\Python\Python%%V\python.exe" set "PYCMD=%LocalAppData%\Programs\Python\Python%%V\python.exe"
if not defined PYCMD set "PYCMD=python"
"%PYCMD%" -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto missing
echo.
echo   MarketPulse
echo   1. Пример без сети
echo   2. Telegram без AI
echo   3. Telegram с OpenAI
echo   4. Автоматические тесты
echo.
choice /C 1234 /N /M "Выберите 1, 2, 3 или 4 "
if errorlevel 4 goto tests
if errorlevel 3 goto ai
if errorlevel 2 goto bot
"%PYCMD%" main.py
goto done
:bot
"%PYCMD%" main.py --bot
goto done
:ai
"%PYCMD%" main.py --bot --ai
goto done
:tests
"%PYCMD%" -m unittest discover -v
goto done
:missing
echo Установите Python версии 3.10 или новее и добавьте его в PATH.
:done
pause
