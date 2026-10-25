# -Mode selects the UI. scenarios/live enable manual real-model sessions.
param(
    [switch]$Rebuild,
    [switch]$Live,
    [ValidateSet('demo', 'scenarios', 'live')][string]$Mode = 'demo',
    [ValidateRange(1,8192)][int]$MaxTokens
)

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$frontendPath = Join-Path $projectRoot 'frontend'
$indexPath = Join-Path $frontendPath 'dist\index.html'
if ($Live -and $Mode -eq 'demo') { $Mode = 'live' }
$enableLive = $Live -or $Mode -ne 'demo'
$sitePort = if ($enableLive) { 8768 } else { 8767 }
$siteUrl = "http://127.0.0.1:$sitePort"

function Test-TemporalMemory {
    try {
        $health = Invoke-RestMethod -Uri "$siteUrl/api/health" -TimeoutSec 2
        return ($health.status -eq 'ok' -and $health.protocol -eq 'online-v1')
    }
    catch { return $false }
}

try {
    if ($Rebuild -or -not (Test-Path -LiteralPath $indexPath)) {
        if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
            throw 'Node.js/npm is required to build the frontend. Install Node.js 22.12+ and retry.'
        }
        if (-not (Test-Path -LiteralPath (Join-Path $frontendPath 'node_modules'))) {
            & npm.cmd --prefix $frontendPath ci
            if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
        }
        & npm.cmd --prefix $frontendPath run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    }

    if (-not (Test-TemporalMemory)) {
        if (Get-NetTCPConnection -State Listen -LocalPort $sitePort -ErrorAction SilentlyContinue) {
            throw "Port $sitePort is occupied or TemporalMemory is still starting. Retry after checking that service."
        }
        if (-not (Test-Path -LiteralPath $pythonPath)) {
            throw 'Missing .venv\Scripts\python.exe. Follow the Python setup in README.md first.'
        }
        $logDirectory = Join-Path $projectRoot 'runs\launcher'
        New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
        $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
        $stdoutPath = Join-Path $logDirectory "$stamp.stdout.log"
        $stderrPath = Join-Path $logDirectory "$stamp.stderr.log"
        $serverScript = Join-Path $projectRoot 'scripts\run_api.py'
        $serverArguments = @('-X', 'utf8', ('"' + $serverScript + '"'), '--port', "$sitePort")
        if ($enableLive) {
            $liveDirectory = Join-Path $projectRoot 'runs\online-live'
            $serverArguments += @('--allow-live', '--data-dir', ('"' + $liveDirectory + '"'))
        }
        if ($PSBoundParameters.ContainsKey('MaxTokens')) {
            $serverArguments += @('--max-tokens', "$MaxTokens")
        }
        $serverProcess = Start-Process -FilePath $pythonPath `
            -ArgumentList $serverArguments `
            -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath
        $modeName = if ($enableLive) { 'Live (manual requests only)' } else { 'Mock' }
        Write-Host "Starting TemporalMemory in $modeName mode (PID $($serverProcess.Id))..."
        $deadline = (Get-Date).AddSeconds(30)
        $ready = $false
        do {
            $serverProcess.Refresh()
            if ($serverProcess.HasExited) {
                throw "Backend exited. See $stderrPath (install README.md optional dependencies if missing)."
            }
            $ready = Test-TemporalMemory
            if (-not $ready) { Start-Sleep -Milliseconds 500 }
        } while (-not $ready -and (Get-Date) -lt $deadline)
        if (-not $ready) { throw "Backend is not ready. See $stderrPath" }
        Write-Host "Backend logs: $logDirectory"
    }
    else {
        Write-Host 'Reusing the running TemporalMemory service.'
    }

    if ($enableLive) {
        $capabilities = Invoke-RestMethod -Uri "$siteUrl/api/capabilities" -TimeoutSec 5
        if (-not $capabilities.live_enabled) {
            throw "The service on port $sitePort does not enable real models. Check that service before retrying."
        }
        Write-Host 'Real model calls occur only when you submit a message in a live session. Costs may apply.'
        Write-Host "Generation output cap: $($capabilities.generation_max_tokens) tokens."
        if ($PSBoundParameters.ContainsKey('MaxTokens') -and $capabilities.generation_max_tokens -ne $MaxTokens) {
            Write-Warning 'The reused service has a different token cap. Restart it explicitly to apply -MaxTokens; no process was stopped.'
        }
    }

    $pageUrl = "$siteUrl/?app=$Mode"
    Write-Host "Opening $pageUrl"
    Start-Process $pageUrl
}
catch {
    Write-Host "Startup failed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'The launcher has not deleted any project files.'
    if ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
        Read-Host 'Press Enter to close after reading the error' | Out-Null
    }
    exit 1
}
