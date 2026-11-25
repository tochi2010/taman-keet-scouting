$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path ".venv\Scripts\python.exe")) {
  throw "Falta .venv. Ejecuta .\install.ps1 primero."
}
& .\.venv\Scripts\python.exe -m integrations.google_setup
