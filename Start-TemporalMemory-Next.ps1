param(
  [int]$Port = 8010,
  [switch]$BuildFrontend
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

if ($BuildFrontend) {
  npm.cmd --prefix frontend run build
  if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
}

$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Missing .venv. Create the project virtual environment first.' }
$env:PYTHONPATH = Join-Path $projectRoot 'src'
Write-Host "Starting TemporalMemory independent backend on http://127.0.0.1:$Port/?backend=next"
& $python -m uvicorn temporal_memory_next.api.routes:create_app --factory --host 127.0.0.1 --port $Port
