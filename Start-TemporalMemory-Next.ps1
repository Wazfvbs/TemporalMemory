param(
  [ValidateRange(1, 65535)]
  [int]$Port = 8010,
  [switch]$BuildFrontend,
  [switch]$Live,
  [ValidateNotNullOrEmpty()][string]$DataDir,
  [ValidateRange(1, 2147483647)][int]$MaxRequests
)

$ErrorActionPreference = 'Stop'
if (-not $Live -and ($PSBoundParameters.ContainsKey('DataDir') -or $PSBoundParameters.ContainsKey('MaxRequests'))) {
  throw '-DataDir and -MaxRequests require -Live.'
}
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
  throw 'Missing .venv. Follow docs/guides/GETTING_STARTED.md first.'
}

$probe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
try {
  $probe.ExclusiveAddressUse = $true
  $probe.Start()
} catch [System.Net.Sockets.SocketException] {
  throw "Cannot listen on 127.0.0.1:$Port ($($_.Exception.Message)). Select a free -Port."
} finally {
  $probe.Stop()
}

$previousPythonPath = $env:PYTHONPATH
Push-Location -LiteralPath $PSScriptRoot
try {
  if ($BuildFrontend -or ($Live -and -not (Test-Path -LiteralPath 'frontend/dist/index.html' -PathType Leaf))) {
    if ($Live -and -not (Test-Path -LiteralPath 'frontend/node_modules' -PathType Container)) {
      npm.cmd --prefix frontend ci
      if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
    }
    npm.cmd --prefix frontend run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
  }
  if (-not (Test-Path -LiteralPath 'frontend/dist/index.html' -PathType Leaf)) {
    throw 'Missing frontend/dist/index.html. Run npm.cmd --prefix frontend ci, then run this launcher with -BuildFrontend.'
  }
  $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
  Write-Host "Starting TemporalMemory independent backend on http://127.0.0.1:$Port/?backend=next"
  if ($Live) {
    $liveArguments = @('--live', '--port', $Port)
    if ($PSBoundParameters.ContainsKey('DataDir')) { $liveArguments += @('--data-dir', $DataDir) }
    if ($PSBoundParameters.ContainsKey('MaxRequests')) { $liveArguments += @('--max-requests', $MaxRequests) }
    & $python -X utf8 scripts/run_next_api.py @liveArguments
  } else {
    & $python -X utf8 -m uvicorn temporal_memory_next.api.routes:create_app --factory --host 127.0.0.1 --port $Port
  }
  if ($LASTEXITCODE -ne 0) { throw "Uvicorn exited with code $LASTEXITCODE." }
} finally {
  $env:PYTHONPATH = $previousPythonPath
  Pop-Location
}
