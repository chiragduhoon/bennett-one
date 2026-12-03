# Starts everything BENNETT ONE needs, each in its own window, plus the watchdog that restarts anything that stops.
#   .\scripts\start.ps1
# Then open http://localhost:5173
$root = Split-Path $PSScriptRoot -Parent
New-Item -ItemType Directory -Force "$env:TEMP\bennett-logs" | Out-Null

# 1) Project database (PostgreSQL on port 5433)
& "$PSScriptRoot\db.ps1" start

# 2) SSH tunnel to the GPU server running Ollama (Qwen3-14B + bge-m3); host comes from GPU_SSH_HOST in backend/.env
cmd /c start "GPU tunnel (keep open)" powershell -NoExit -File "$PSScriptRoot\tunnel.ps1"

# 3) Backend API (FastAPI) on :8000 (docs at http://localhost:8000/docs)
cmd /c start "Backend (keep open)" powershell -NoExit -Command "cd '$root\backend'; uv run uvicorn app.main:app --port 8000 2>&1 | Tee-Object `$env:TEMP\bennett-logs\backend.log"

# 4) Frontend (React/Vite) on :5173
cmd /c start "Website (keep open)" powershell -NoExit -Command "cd '$root\frontend'; npm run dev"

# 5) Watchdog: checks everything every minute, restarts what stopped, keeps the laptop awake
cmd /c start "Watchdog (keep open)" powershell -NoExit -ExecutionPolicy Bypass -File "$PSScriptRoot\watchdog.ps1"

Write-Host "Starting... open http://localhost:5173 in ~20 seconds."
