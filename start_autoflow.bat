@echo off
title AI Video AutoFlow Launcher
echo Starting FastAPI Control Plane on http://127.0.0.1:8000 ...
start "AutoFlow-Backend" cmd /k ".\.venv\Scripts\uvicorn.exe backend.app.main:app --host 127.0.0.1 --port 8000"

echo Starting Admin Dashboard on http://127.0.0.1:5173 ...
start "AutoFlow-Frontend" cmd /k "cd frontend && npm run dev"

echo Both services launched on 127.0.0.1!
