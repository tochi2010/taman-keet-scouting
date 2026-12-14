param([switch]$NoBrowser, [switch]$NoDesktop)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$profileDir = [Environment]::GetFolderPath("UserProfile")
$scouts = Join-Path $root "Scouts"
if (-not (Test-Path -LiteralPath (Join-Path $scouts "package.json"))) {
  $scouts = Join-Path $profileDir "Scouts"
}
$logDir = Join-Path $env:LOCALAPPDATA "TamanKeetScouting\logs"
$null = New-Item -Path $logDir -ItemType Directory -Force
$mutex = New-Object System.Threading.Mutex($false, "Local\TamanKeetScoutingLauncher")
$locked = $false

function Test-Ready($Service) {
  try {
    if ($Service.Name -eq "captura") {
      $health = Invoke-RestMethod ($Service.Url + "api/health") -TimeoutSec 2
      return $health.ok -and $health.service -eq "taman-keet-ai-scout"
    }
    $page = Invoke-WebRequest $Service.Url -UseBasicParsing -TimeoutSec 2
    return $page.StatusCode -eq 200 -and $page.Content -match "<title>Scouting"
  } catch {
    return $false
  }
}

try {
  $locked = $mutex.WaitOne(0)
  if (-not $locked) { return }
  $keys = Join-Path $root "API_KEYS.txt"
  if (-not (Test-Path -LiteralPath $keys)) {
    Copy-Item -LiteralPath (Join-Path $root "API_KEYS.example.txt") -Destination $keys
  }
  $venvPython = Join-Path $root ".venv\Scripts\python.exe"
  $vite = Join-Path $scouts "node_modules\vite\bin\vite.js"
  if (-not (Test-Path -LiteralPath $venvPython) -or -not (Test-Path -LiteralPath $vite)) {
    & (Join-Path $root "install.ps1") -ScoutsDirectory $scouts
  }

  $services = @(
    @{ Name = "captura"; Port = 8000; Url = "http://127.0.0.1:8000/"; Directory = $root
       Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $root "start.ps1") + '"' }
    @{ Name = "scouting"; Port = 5173; Url = "http://127.0.0.1:5173/"; Directory = $scouts
       Arguments = '-NoProfile -Command "npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort; exit $LASTEXITCODE"' }
  )
  foreach ($service in $services) {
    if (Test-Ready $service) { continue }
    if (Get-NetTCPConnection -LocalPort $service.Port -State Listen -ErrorAction SilentlyContinue) {
      throw "El puerto $($service.Port) está ocupado y no responde como $($service.Name)."
    }
    $service.Process = Start-Process powershell.exe -WindowStyle Hidden -PassThru `
      -ArgumentList $service.Arguments -WorkingDirectory $service.Directory `
      -RedirectStandardOutput (Join-Path $logDir "$($service.Name).log") `
      -RedirectStandardError (Join-Path $logDir "$($service.Name).error.log")
  }
  foreach ($service in $services) {
    $deadline = [DateTime]::UtcNow.AddSeconds(120)
    while (-not (Test-Ready $service)) {
      if (($service.Process -and $service.Process.HasExited) -or [DateTime]::UtcNow -ge $deadline) {
        throw "No arrancó $($service.Name) en el puerto $($service.Port). Revisa los registros en $logDir."
      }
      Start-Sleep -Milliseconds 500
    }
  }
  $health = Invoke-RestMethod "http://127.0.0.1:8000/api/health" -TimeoutSec 2
  $manualWeb = $health.mode.Trim() -ieq "GEMINI_WEB_LOCAL"
  if (-not $NoBrowser) {
    if ($manualWeb) {
      $bridge = Join-Path $root "TamanKeet-Gemini-Bridge.exe"
      if (Test-Path -LiteralPath $bridge) {
        try {
          # A single managed process opens both tabs and its diagnostic console.
          $result = Invoke-RestMethod "http://127.0.0.1:8000/api/gemini-desktop/start" -Method Post -Headers @{"X-Scouting-Action"="gemini-desktop"} -TimeoutSec 15
          if (-not $result.running) { throw "El puente no se inició." }
          Write-Host "Gemini y Scouting se abrirán en el mismo Chrome."
        } catch {
          Write-Warning "No se pudo iniciar el puente. Puedes iniciarlo desde Captura."
          Start-Process "http://127.0.0.1:5173/?vista=captura"
        }
      } else {
        Start-Process "http://127.0.0.1:5173/?vista=captura"
      }
    } else {
      foreach ($service in $services) { Start-Process $service.Url }
    }
  }
  if ($manualWeb -or $health.mode.Trim() -ieq "GEMINI_WEB_DRIVE") { $NoDesktop = $true }
  if (-not $NoDesktop) {
    $pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
    if (-not (Test-Path -LiteralPath $pythonw)) {
      $pythonw = Join-Path $root ".venv\Scripts\python.exe"
    }
    # Avoid opening duplicate windows when launching the shortcut twice.
    $existing = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -match 'desktop[.]monitor' })
    if (-not $existing.Count) {
      $desktopArgs = '-m desktop.monitor'
      try {
        Start-Process -FilePath $pythonw -ArgumentList $desktopArgs -WorkingDirectory $root
      } catch {
        Write-Warning "No se abrió el visualizador Python. Puedes iniciarlo manualmente: .venv\Scripts\python.exe -m desktop.monitor"
      }
    }
  }
  Write-Host "Servicios listos en los puertos 8000 y 5173. Visualizador Python: $(-not $NoDesktop)."
} catch {
  Add-Content -LiteralPath (Join-Path $logDir "inicio.error.log") -Value $_.Exception.Message
  throw
} finally {
  if ($locked) { $mutex.ReleaseMutex() }
  $mutex.Dispose()
}
