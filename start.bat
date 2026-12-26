@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
>>"%~dp0wug.log" echo %date% %time%  launcher: bat started in %CD%

echo.
echo   windows-use
echo   -----------
echo   الفولدر: %CD%
echo.

if not exist "%~dp0app.py" (
    echo   مفيش ملف app.py جنب المشغّل في الفولدر ده.
    >>"%~dp0wug.log" echo %date% %time%  launcher: app.py missing
    echo.
    pause
    exit /b 1
)

set "FOUND="

rem 1) البايثون المحفوظ
if exist "%~dp0windows-use-wake\wake_python.txt" (
    set "SAVED="
    for /f "usebackq delims=" %%A in ("%~dp0windows-use-wake\wake_python.txt") do if not defined SAVED set "SAVED=%%A"
    if defined SAVED call :check "!SAVED!"
) else (
    >>"%~dp0wug.log" echo %date% %time%  launcher: no saved interpreter file
)

rem 2) py -3.12
if not defined FOUND (
    for /f "delims=" %%P in ('py -3.12 -c "import sys;print(sys.executable)" 2^>nul') do call :check "%%P"
)

rem 3) مسارات python.org المعتادة
if not defined FOUND call :check "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined FOUND call :check "%ProgramFiles%\Python312\python.exe"

rem 4) أي python على PATH (بعد فحص النسخة)
if not defined FOUND (
    for /f "delims=" %%P in ('where python 2^>nul') do if not defined FOUND call :check "%%P"
)

if not defined FOUND goto :nopython

set "LAUNCH=%FOUND%"
for %%P in ("%FOUND%") do if exist "%%~dpPpythonw.exe" set "LAUNCH=%%~dpPpythonw.exe"

echo   باستخدام: %LAUNCH%
>>"%~dp0wug.log" echo %date% %time%  launcher: bat using %LAUNCH%
start "" "%LAUNCH%" "%~dp0app.py"
if errorlevel 1 goto :failed

echo.
echo   البرنامج بيقوم دلوقتي. الصفحة بتفتح لوحدها على:
echo   http://127.0.0.1:8765
echo.
echo   لو مافتحتش لوحدها، افتح اللينك ده في المتصفح.
echo   النافذة دي تقدر تقفلها.
echo.
timeout /t 6 >nul
exit /b 0

:check
set "CAND=%~1"
if "%CAND%"=="" goto :eof
if not exist "%CAND%" goto :eof
"%CAND%" -c "import sys;sys.exit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>nul
if errorlevel 1 (
    >>"%~dp0wug.log" echo %date% %time%  launcher: not usable %CAND%
    echo   مش صالح: %CAND%
    goto :eof
)
set "FOUND=%CAND%"
goto :eof

:nopython
echo   مفيش بايثون 3.12 شغال على الجهاز.
echo.
echo   ثبّت نسخة 3.12 من python.org، وعلم على Add python.exe to PATH،
echo   وبعدها افتح start.bat تاني.
echo.
>>"%~dp0wug.log" echo %date% %time%  launcher: no python 3.12 found
pause
exit /b 1

:failed
echo   مش قادر أشغّل البرنامج بالبايثون اللي لقيته.
echo.
>>"%~dp0wug.log" echo %date% %time%  launcher: start failed
pause
exit /b 1
