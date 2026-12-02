@echo off
title AgentFlow Launcher
echo.
echo  Starting AgentFlow Backend  (port 8000) ...
echo  Starting AgentFlow Frontend (port 5173) ...
echo.
echo  Two terminal windows will open.
echo  Close the corresponding window to stop a service.
echo.

start "AgentFlow-Backend" cmd /k "cd /d C:\Users\curry\WorkBuddy\2026-11-28-18-13-28\agentflow && C:\Users\curry\.workbuddy\binaries\python\envs\agentflow\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"

start "AgentFlow-Frontend" cmd /k "cd /d C:\Users\curry\WorkBuddy\2026-11-28-18-13-28\agentflow\frontend && C:\Users\curry\.workbuddy\binaries\node\versions\22.22.2-2\node.exe node_modules\vite\bin\vite.js --port 5173 --host 127.0.0.1"

exit
