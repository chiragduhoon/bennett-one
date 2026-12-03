# Keeps BENNETT ONE up: every minute it checks the database, GPU tunnel, AI model, backend, website and OneDrive,
# and restarts whatever is down. It also keeps the laptop awake (no sleep) while this window is open.
#   .\scripts\watchdog.ps1        (keep this window open; close it to stop watching)
$root = Split-Path $PSScriptRoot -Parent
$logDir = if ($env:OneDrive -and (Test-Path $env:OneDrive)) { Join-Path $env:OneDrive "BENNETT ONE logs" } else { Join-Path $root "data\logs" }
New-Item -ItemType Directory -Force $logDir | Out-Null
New-Item -ItemType Directory -Force "$env:TEMP\bennett-logs" | Out-Null

# Keep the computer awake while this runs (ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED).
Add-Type -Namespace Win32 -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);'
[Win32.Power]::SetThreadExecutionState([uint32]"0x80000041") | Out-Null

function Write-Log($msg) {
  $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  WATCHDOG   $msg"
  Write-Host $line
  try { Add-Content -Path (Join-Path $logDir "mail-$(Get-Date -Format yyyy-MM-dd).log") -Value $line -Encoding UTF8 } catch {}
}
function Test-Url($url, $timeout = 5) {
  try { Invoke-WebRequest $url -UseBasicParsing -TimeoutSec $timeout | Out-Null; $true } catch { $false }
}
function Test-Port($port) { Test-NetConnection localhost -Port $port -InformationLevel Quiet -WarningAction SilentlyContinue }

$graceUntil = @{}   # after a restart, give that part time to come up before checking it again
function In-Grace($name) { $graceUntil.ContainsKey($name) -and (Get-Date) -lt $graceUntil[$name] }
function Set-Grace($name, $seconds) { $graceUntil[$name] = (Get-Date).AddSeconds($seconds) }
$lastWarm = Get-Date "2000-01-01"

Write-Log "started: checking every 60 s; laptop kept awake while this window is open"
while ($true) {
  # 1) database
  if (-not (In-Grace "db") -and -not (Test-Port 5433)) {
    Write-Log "database down: restarting"
    try { & "$PSScriptRoot\db.ps1" start | Out-Null } catch { Write-Log "database restart failed: $_" }
    Set-Grace "db" 30
  }

  # 2) GPU tunnel (tunnel.ps1 reconnects by itself; restart the window only if no ssh is running at all)
  if (-not (In-Grace "tunnel") -and -not (Test-Url "http://localhost:11435/api/tags")) {
    if (-not (Get-Process ssh -ErrorAction SilentlyContinue)) {
      Write-Log "GPU tunnel down: opening a new tunnel window"
      Start-Process cmd -ArgumentList "/c", "start", "`"GPU tunnel (keep open)`"", "powershell", "-NoExit", "-File", "`"$PSScriptRoot\tunnel.ps1`""
    } else {
      Write-Log "GPU tunnel not answering: it is reconnecting"
    }
    Set-Grace "tunnel" 45
  }

  # 3) keep the AI model and the search model loaded on the GPU (every 10 minutes)
  if (((Get-Date) - $lastWarm).TotalMinutes -ge 10 -and (Test-Url "http://localhost:11435/api/tags")) {
    try {
      Invoke-RestMethod http://localhost:11435/api/generate -Method Post -ContentType application/json -TimeoutSec 180 `
        -Body '{"model":"bennett-qwen3-14b","prompt":"OK","stream":false,"keep_alive":"24h","options":{"num_predict":1}}' | Out-Null
      Invoke-RestMethod http://localhost:11435/api/embed -Method Post -ContentType application/json -TimeoutSec 90 `
        -Body '{"model":"hf.co/gpustack/bge-m3-GGUF:Q8_0","input":"ok","keep_alive":"24h"}' | Out-Null
      $lastWarm = Get-Date
    } catch { Write-Log "AI model not answering: $($_.Exception.Message)" }
  }

  # 4) backend (needs two failed checks in a row, so a slow moment is not mistaken for a crash)
  if (-not (In-Grace "backend")) {
    if (-not (Test-Url "http://localhost:8000/api/health" 10)) {
      Start-Sleep 10
      if (-not (Test-Url "http://localhost:8000/api/health" 10)) {
        Write-Log "backend down: restarting"
        Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*uvicorn*app.main:app*' } |
          ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }
        Start-Process cmd -ArgumentList "/c", "start", "`"Backend (keep open)`"", "powershell", "-NoExit", "-Command",
          "`"cd '$root\backend'; uv run uvicorn app.main:app --port 8000 2>&1 | Tee-Object `$env:TEMP\bennett-logs\backend.log`""
        Set-Grace "backend" 90
      }
    }
  }

  # 5) website
  if (-not (In-Grace "web") -and -not (Test-Url "http://localhost:5173")) {
    Write-Log "website down: restarting"
    Start-Process cmd -ArgumentList "/c", "start", "`"Website (keep open)`"", "powershell", "-NoExit", "-Command", "`"cd '$root\frontend'; npm run dev`""
    Set-Grace "web" 60
  }

  # 6) OneDrive (uploads the shared log)
  if (-not (Get-Process OneDrive -ErrorAction SilentlyContinue)) {
    $od = @("$env:ProgramFiles\Microsoft OneDrive\OneDrive.exe", "$env:LOCALAPPDATA\Microsoft\OneDrive\OneDrive.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($od) { Write-Log "OneDrive not running: starting it"; Start-Process $od -ArgumentList "/background" }
  }

  [Win32.Power]::SetThreadExecutionState([uint32]"0x80000041") | Out-Null
  Start-Sleep 60
}
