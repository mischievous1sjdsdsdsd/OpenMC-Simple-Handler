@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem =====================================================================
rem  OpenMC Smart Simulator 启动脚本
rem  开箱即用：直接双击即可，所有路径相对项目根目录。
rem  自定义环境（可选）：复制 config.example.json -> config.local.json
rem    编辑所需项即可；或用下面的环境变量覆盖（env > config.local.json > 默认值）。
rem    可覆盖项：OPENMC_VM_HOST / OPENMC_VM_USER / OPENMC_VM_PWD / LLM_SERVER_URL
rem             LLM_PORT / LLM_NGL / LLM_THREADS / LLM_CONTEXT 等（见 config.py）
rem =====================================================================
if not defined LLM_PORT        set LLM_PORT=8080
if not defined LLM_CONTEXT     set LLM_CONTEXT=8192
if not defined LLM_NGL         set LLM_NGL=0
if not defined LLM_THREADS     set LLM_THREADS=4
if not defined LLM_DEFAULT_MODEL set LLM_DEFAULT_MODEL=qwen2.5-3b-instruct-q4_k_m.gguf
set LLM_SERVER_URL=http://127.0.0.1:%LLM_PORT%

echo Starting LLM server (port %LLM_PORT%)...
start "" /B "llm\runtime\llama-server.exe" -m "llm\models\%LLM_DEFAULT_MODEL%" --host 127.0.0.1 --port %LLM_PORT% -c %LLM_CONTEXT% -ngl %LLM_NGL% -t %LLM_THREADS% --no-webui
echo Waiting for LLM model to load...
powershell -Command "for(=0; -lt 45;++){Start-Sleep 2;try{(Invoke-WebRequest -Uri http://127.0.0.1:%LLM_PORT%/health -TimeoutSec 2 -UseBasicParsing)|Out-Null;Write-Host ' LLM OK';break}catch{}}"
echo Starting Web frontend (port 5000)...
rem  优先用 LLM_FRONTEND_PY（指向自定义 python），否则用打包的 D:\Games\Python3
if not defined LLM_FRONTEND_PY set LLM_FRONTEND_PY=D:\Games\Python3\python.exe
start "" /B "%LLM_FRONTEND_PY%" -X utf8 "web\web_app.py"
powershell -Command "for(=0; -lt 10;++){Start-Sleep 1;try{(Invoke-WebRequest -Uri http://127.0.0.1:5000/ -TimeoutSec 2 -UseBasicParsing)|Out-Null;Write-Host ' Web OK';break}catch{}}"
echo.
echo ========================================
echo  Services started:
echo  Web:  http://127.0.0.1:5000
echo  LLM:  http://127.0.0.1:%LLM_PORT%
echo ========================================
start http://127.0.0.1:5000
timeout /t 5 /nobreak >nul
