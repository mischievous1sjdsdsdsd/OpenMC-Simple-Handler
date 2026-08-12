@echo off
chcp 65001 >nul
taskkill /F /PID 8312 >nul 2>&1
timeout /t 2 /nobreak >nul
cd /d "C:\Users\86177\Downloads\openmc-smart-simulator"
start "" /B "D:\Games\Python3\python.exe" -X utf8 "web\web_app.py"
timeout /t 3 /nobreak >nul
