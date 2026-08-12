@echo off
chcp 65001 >nul
echo Stopping services...
taskkill /F /IM llama-server.exe >nul 2>&1
powershell -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*web_app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Web (5000) and LLM (8080) stopped.
timeout /t 3 /nobreak >nul
