param(
  [ValidateSet('Start','Stop')][string]$Action = 'Start',
  [int]$Port = 8010,
  [int]$PhoenixPort = 6006,
  [switch]$Install,
  [switch]$Build,
  [switch]$NoBrowser
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$runtimeRoot = Join-Path $projectRoot 'runs\observability'
$statePath = Join-Path $runtimeRoot 'processes.json'
New-Item -ItemType Directory -Force -Path $runtimeRoot | Out-Null

function Stop-OwnedProcess($entry) {
  $process = Get-Process -Id $entry.pid -ErrorAction SilentlyContinue
  if (-not $process -or $process.StartTime.ToUniversalTime().ToString('o') -ne $entry.started) { return }
  # A Windows venv executable can launch a Python child. Stop only this owned tree.
  $all = @(Get-CimInstance Win32_Process)
  $ids = [System.Collections.Generic.List[int]]::new()
  $ids.Add([int]$entry.pid)
  for ($i=0; $i -lt $ids.Count; $i++) {
    foreach ($child in $all | Where-Object { $_.ParentProcessId -eq $ids[$i] }) { $ids.Add([int]$child.ProcessId) }
  }
  for ($i=$ids.Count-1; $i -ge 0; $i--) { Stop-Process -Id $ids[$i] -ErrorAction SilentlyContinue }
}
if ($Action -eq 'Stop') {
  if (Test-Path -LiteralPath $statePath) {
    $entries = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    foreach ($entry in $entries) { Stop-OwnedProcess $entry }
    '[]' | Set-Content -LiteralPath $statePath -Encoding UTF8
  }
  Write-Host 'Diagnostic services stopped. Databases and recordings retained.'
  return
}

$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$phoenixPython = Join-Path $runtimeRoot 'phoenix-env\Scripts\python.exe'
if ($Install) {
  if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'Install uv first, or follow docs/guides/OBSERVABILITY.md.' }
  if (-not (Test-Path -LiteralPath $phoenixPython)) {
    uv venv (Join-Path $runtimeRoot 'phoenix-env') --python $python
    if ($LASTEXITCODE -ne 0) { throw 'Phoenix environment creation failed.' }
  }
  uv pip install --python $phoenixPython -r (Join-Path $projectRoot 'tools\observability\requirements.txt')
  if ($LASTEXITCODE -ne 0) { throw 'Phoenix installation failed.' }
  uv pip install --python $python -r (Join-Path $projectRoot 'tools\observability\client-requirements.txt')
  if ($LASTEXITCODE -ne 0) { throw 'OTLP client installation failed.' }
  foreach ($folder in @('frontend','tools\kedro-view')) {
    Push-Location (Join-Path $projectRoot $folder)
    try { npm.cmd ci; if ($LASTEXITCODE -ne 0) { throw "npm ci failed: $folder" } } finally { Pop-Location }
  }
}
if (-not (Test-Path -LiteralPath $phoenixPython)) { throw 'Run this script with -Install -Build first.' }
foreach ($folder in @('frontend','tools\kedro-view')) {
  if ($Build -or -not (Test-Path -LiteralPath (Join-Path $projectRoot "$folder\dist\index.html"))) {
    Push-Location (Join-Path $projectRoot $folder)
    try { npm.cmd run build; if ($LASTEXITCODE -ne 0) { throw "Build failed: $folder" } } finally { Pop-Location }
  }
}
foreach ($number in @($Port,$PhoenixPort,($PhoenixPort+1))) {
  $probe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback,$number)
  try { $probe.Start() } catch {
    throw "Port $number is occupied. Existing services were not stopped. Use -Action Stop for this launcher or select other ports."
  } finally { $probe.Stop() }
}
$environment = @{
  PYTHONUTF8 = '1'; PYTHONIOENCODING = 'utf-8';
  PYTHONPATH = (Join-Path $projectRoot 'src'); TM_OBSERVE = '1';
  TM_OTLP_ENDPOINT = "http://127.0.0.1:$PhoenixPort/v1/traces"; TM_PHOENIX_URL = "http://127.0.0.1:$PhoenixPort";
  PHOENIX_WORKING_DIR = (Join-Path $runtimeRoot 'phoenix-data'); PHOENIX_HOST = '127.0.0.1';
  PHOENIX_PORT = "$PhoenixPort"; PHOENIX_GRPC_PORT = "$($PhoenixPort+1)";
  PHOENIX_DISABLE_AGENT_ASSISTANT = 'true'; PHOENIX_ENABLE_MCP_SERVER = 'false'; PHOENIX_TELEMETRY_ENABLED = 'false'
}
$previous = @{}
$owned = [System.Collections.Generic.List[object]]::new()
function Start-Owned($executable, $arguments, $name) {
  $process = Start-Process -FilePath $executable -ArgumentList $arguments -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $runtimeRoot "$name.out.log") -RedirectStandardError (Join-Path $runtimeRoot "$name.err.log")
  $owned.Add(@{pid=$process.Id; started=$process.StartTime.ToUniversalTime().ToString('o'); name=$name})
  ConvertTo-Json -InputObject @($owned.ToArray()) | Set-Content -LiteralPath $statePath -Encoding UTF8
}
function Wait-Ready($url, $seconds) {
  $deadline = (Get-Date).AddSeconds($seconds)
  do {
    try { Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2 | Out-Null; return } catch { Start-Sleep -Milliseconds 500 }
  } while ((Get-Date) -lt $deadline)
  throw "Service did not become ready: $url. See $runtimeRoot logs."
}
try {
  foreach ($name in $environment.Keys) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name,'Process')
    [Environment]::SetEnvironmentVariable($name,$environment[$name],'Process')
  }
  Write-Host 'Starting local Phoenix (first startup may take a few minutes)...'
  Start-Owned $phoenixPython '-m phoenix.server.main serve' 'phoenix'
  Wait-Ready "http://127.0.0.1:$PhoenixPort/" 180
  Start-Owned $python "scripts/run_next_observed.py --port $Port" 'backend'
  Wait-Ready "http://127.0.0.1:$Port/api/rebuild/health" 30
  Write-Host "Workbench (Mock): http://127.0.0.1:$Port/?backend=next"
  Write-Host "Phoenix: http://127.0.0.1:$PhoenixPort"
  Write-Host "Kedro comparison: http://127.0.0.1:$Port/diagnostics/kedro/"
  Write-Host 'Stop with: .\Start-TemporalMemory-Diagnostics.ps1 -Action Stop'
  if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port/?backend=next" }
} catch {
  foreach ($entry in $owned) { Stop-OwnedProcess $entry }
  throw
} finally {
  foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name,$previous[$name],'Process') }
}
