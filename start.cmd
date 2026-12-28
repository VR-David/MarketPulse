@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYCMD="
for %%V in (313 312 311 310 314) do if not defined PYCMD if exist "%LocalAppData%\Programs\Python\Python%%V\python.exe" set "PYCMD=%LocalAppData%\Programs\Python\Python%%V\python.exe"
if not defined PYCMD set "PYCMD=python"
"%PYCMD%" -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto missing
echo.
echo   MarketPulse
echo   1. Пример без сети
echo   2. Telegram по правилам
echo   3. Telegram с локальным ИИ Qwen
echo   4. Автоматические тесты
echo   5. Пример с локальным ИИ без Telegram
echo   6. Telegram с вопросами через подписку ChatGPT
echo.
echo   Для пунктов 3 и 5 при первом запуске загрузится Qwen, около 510 МБ.
echo   Для пункта 6 войдите в Codex CLI через ChatGPT на этом компьютере.
echo.
choice /C 123456 /N /M "Выберите пункт от 1 до 6 "
if errorlevel 6 goto chatgpt
if errorlevel 5 goto demoai
if errorlevel 4 goto tests
if errorlevel 3 goto ai
if errorlevel 2 goto bot
"%PYCMD%" main.py
goto done
:bot
"%PYCMD%" main.py --bot
goto done
:chatgpt
set "LOCALMODE="
if exist ".venv-ai\Scripts\python.exe" if exist ".venv-ai\qwen2.5-0.5b-instruct-q4_k_m.gguf" set "LOCALMODE=--local"
"%PYCMD%" main.py --bot --chatgpt %LOCALMODE%
goto done
:ai
set "BOTMODE=--bot"
goto localmodel
:demoai
set "BOTMODE="
:localmodel
"%PYCMD%" local_ai.py --setup
if errorlevel 1 goto done
"%PYCMD%" main.py --local %BOTMODE%
goto done
:tests
"%PYCMD%" -m unittest discover -v
goto done
:missing
echo Установите Python версии 3.10 или новее и добавьте его в PATH.
:done
pause
