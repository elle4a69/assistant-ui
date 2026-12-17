@echo off
REM Start Browser-Automation app: backend (FastAPI :8350) + frontend (React :3350)
set ROOT=%~dp0

start "Backend :8350" cmd /k "cd /d %ROOT%backend && python -m uvicorn server:app --host 0.0.0.0 --port 8350 --reload"
start "Frontend :3350" cmd /k "cd /d %ROOT%frontend && set PORT=3350 && set BROWSER=none && node node_modules\@craco\craco\dist\bin\craco.js start"

echo Backend:  http://localhost:8350/api/tools
echo Frontend: http://localhost:3350
