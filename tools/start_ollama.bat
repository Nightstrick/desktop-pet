@echo off
setlocal EnableExtensions
chcp 65001 >nul

set "MODEL=qwen2.5:3b"
set "HOST=http://127.0.0.1:11434"
set "KEEP_ALIVE=30m"
set "OLLAMA_APP=%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
set "NO_PAUSE=0"
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

where ollama >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到 ollama 命令，请先安装 Ollama 并将其加入 PATH。
    goto :fail
)

echo [1/3] 检查 Ollama 服务状态...
curl.exe -sf --max-time 2 "%HOST%/api/tags" >nul 2>&1
if not errorlevel 1 (
    echo       Ollama 服务已在运行中。
    goto :service_ready
)

if exist "%OLLAMA_APP%" (
    echo       正在尝试启动 Ollama 桌面版...
    start "" "%OLLAMA_APP%"
    for /L %%i in (1,1,6) do (
        ping -n 2 127.0.0.1 >nul
        curl.exe -sf --max-time 2 "%HOST%/api/tags" >nul 2>&1
        if not errorlevel 1 goto :service_ready
    )
    echo       桌面版在 6 秒内未就绪，改用后台窗口启动 ollama serve...
) else (
    echo       未找到桌面版路径，直接启动 ollama serve...
)

start "Ollama Serve - 关闭此窗口即停止" cmd /c "ollama serve"
for /L %%i in (1,1,10) do (
    ping -n 2 127.0.0.1 >nul
    curl.exe -sf --max-time 2 "%HOST%/api/tags" >nul 2>&1
    if not errorlevel 1 goto :service_ready
)

echo [错误] Ollama 服务启动超时，请手动运行 ollama serve 排查原因。
goto :fail

:service_ready
echo [2/3] 检查本地模型 %MODEL% ...
ollama list | findstr /i /c:"%MODEL%" >nul 2>&1
if errorlevel 1 (
    echo [错误] 本地未找到模型 %MODEL%，请先执行：
    echo        ollama pull %MODEL%
    goto :fail
)

echo [3/3] 正在预热加载 %MODEL%（常驻 %KEEP_ALIVE%，首次加载请稍候）...
curl.exe -sf --max-time 60 -X POST "%HOST%/api/chat" -H "Content-Type: application/json" -d "{\"model\":\"%MODEL%\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"stream\":false,\"keep_alive\":\"%KEEP_ALIVE%\"}" >nul
if errorlevel 1 (
    echo [错误] 模型预加载请求失败，请检查 Ollama 服务日志。
    goto :fail
)

echo.
echo [完成] %MODEL% 已加载就绪，当前运行状态：
ollama ps
echo.
echo 现在可以打开桌宠直接对话测试了！
echo 如需关闭 Ollama：请右键右下角 Ollama 托盘图标退出，或直接关闭 "Ollama Serve" 窗口。
goto :end_ok

:fail
echo.
if "%NO_PAUSE%"=="0" pause
exit /b 1

:end_ok
echo.
if "%NO_PAUSE%"=="0" pause
exit /b 0
