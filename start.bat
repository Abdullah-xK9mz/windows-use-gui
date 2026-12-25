@echo off
cd /d "%~dp0"
chcp 65001 >nul
title windows-use GUI

rem ضع مفتاح Gemini بتاعك بعد علامة = في السطر اللي تحت، مرة واحدة بس، وبعدين احفظ الملف
rem لو المفتاح متسجل قبل كده جوه الأداة، سيب السطر فاضي زي ما هو
set GEMINI_API_KEY=

python app.py
if errorlevel 1 (
  echo.
  echo Python was not found. Install it from python.org and tick "Add python.exe to PATH".
  echo.
)
pause
