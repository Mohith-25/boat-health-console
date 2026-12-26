<#
.SYNOPSIS
  Start the whole Boat Health Console on this machine, without Docker.

.DESCRIPTION
  Starts PostgreSQL, the backend, the simulator and the dashboard, then opens the browser.

  First run: creates .venv, installs the Python and npm packages, and creates a private
  PostgreSQL database in .local\pgdata. Later runs skip all of that and start in seconds.

  Press Ctrl+C to stop everything. Data is kept in .local\pgdata between runs.
  If the window was closed instead of stopped, run:  .\run.ps1 -Stop

  Needs: Python 3.11+, Node.js 20+, PostgreSQL 14+ (installed; it does not need to be running).

.EXAMPLE
  .\run.ps1
.EXAMPLE
  .\run.ps1 -Stop
#>
param(
    [switch]$Stop,       # stop a previous run (processes and database), then exit
    [switch]$NoBrowser,  # do not open the dashboard in the browser
    [int]$DbPort = 5433  # private PostgreSQL port; 5433 avoids clashing with a system server on 5432
)

# Native tools write progress to stderr; with 'Stop', Windows PowerShell 5.1 would treat that
# as a failure. Exit codes are checked explicitly instead.
$ErrorActionPreference = 'Continue'

$Root    = $PSScriptRoot
$Local   = Join-Path $Root '.local'
$Logs    = Join-Path $Local 'logs'
$PgData  = Join-Path $Local 'pgdata'
$PidFile = Join-Path $Local 'pids.txt'
$VenvPy  = Join-Path $Root '.venv\Scripts\python.exe'
$Ports   = [ordered]@{ backend = 8000; simulator = 9000; dashboard = 5173 }

function Say([string]$msg)  { Write-Host "==> $msg" -ForegroundColor Cyan }
function Note([string]$msg) { Write-Host "    $msg" -ForegroundColor DarkGray }

# Windows PowerShell 5.1 joins -ArgumentList with spaces and no quoting, so quote anything with spaces.
function Join-Args([string[]]$list) {
    ($list | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
}

# Run a tool to completion with its output in a log file; returns the exit code.
function Invoke-Quiet([string]$exe, [string[]]$argList, [string]$logName) {
    $log = Join-Path $Logs "$logName.log"
    # Not -Wait: that also waits for children the tool leaves running (pg_ctl start leaves the server).
    $p = Start-Process -FilePath $exe -ArgumentList (Join-Args $argList) -NoNewWindow -PassThru `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $null = $p.Handle  # keep the handle so ExitCode is readable after exit
    $p.WaitForExit()
    return $p.ExitCode
}

function Show-LogTail([string]$path) {
    foreach ($f in @($path, "$path.err")) {
        if ((Test-Path $f) -and (Get-Item $f).Length -gt 0) {
            Write-Host "---- last lines of $f" -ForegroundColor DarkYellow
            Get-Content $f -Tail 15 | ForEach-Object { Write-Host "    $_" }
        }
    }
}

function Find-PgBin {
    $cmd = Get-Command pg_ctl.exe -ErrorAction SilentlyContinue
    if ($cmd) { return (Split-Path $cmd.Source) }
    $found = @()
    foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($base -and (Test-Path (Join-Path $base 'PostgreSQL'))) {
            $found += Get-ChildItem (Join-Path $base 'PostgreSQL') -Directory |
                Where-Object { Test-Path (Join-Path $_.FullName 'bin\pg_ctl.exe') }
        }
    }
    if ($found.Count -eq 0) { return $null }
    $newest = $found | Sort-Object { [double](($_.Name -replace '[^\d.]', '') + '0') } -Descending | Select-Object -First 1
    return (Join-Path $newest.FullName 'bin')
}

function Find-Python {
    $candidates = @(@('py', '-3'), @('python'), @('python3'))
    foreach ($c in $candidates) {
        if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
        $extra = @($c | Select-Object -Skip 1)
        $ok = & $c[0] @extra -c "import sys; print(sys.version_info >= (3, 11))" 2>$null
        if ($ok -eq 'True') { return ,$c }
    }
    return $null
}

function Test-Port([int]$port) {
    try { $c = New-Object Net.Sockets.TcpClient('127.0.0.1', $port); $c.Close(); return $true }
    catch { return $false }
}

function Get-TextHash([string[]]$files) {
    $text = ($files | ForEach-Object { Get-Content $_ -Raw }) -join "`n"
    $sha = [Security.Cryptography.SHA256]::Create()
    return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))) -replace '-', ''
}

function Stop-All {
    if (Test-Path $PidFile) {
        foreach ($line in Get-Content $PidFile) {
            $id = 0
            if ([int]::TryParse($line, [ref]$id) -and (Get-Process -Id $id -ErrorAction SilentlyContinue)) {
                cmd.exe /c "taskkill /T /F /PID $id >nul 2>&1"
            }
        }
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
    $pgBin = Find-PgBin
    if ($pgBin -and (Test-Path (Join-Path $PgData 'postmaster.pid'))) {
        [void](Invoke-Quiet (Join-Path $pgBin 'pg_ctl.exe') @('-D', $PgData, 'stop', '-m', 'fast') 'pg_stop')
    }
}

function Wait-Http([string]$name, [string]$url, $proc, [int]$timeoutS) {
    $deadline = (Get-Date).AddSeconds($timeoutS)
    while ((Get-Date) -lt $deadline) {
        if ($proc -and $proc.HasExited) {
            Show-LogTail (Join-Path $Logs "$name.log")
            throw "$name exited during start-up (exit code $($proc.ExitCode)). Its log is in .local\logs\$name.log"
        }
        try {
            $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2
            if ($r.StatusCode -lt 500) { return }
        } catch { }
        Start-Sleep -Milliseconds 400
    }
    Show-LogTail (Join-Path $Logs "$name.log")
    throw "$name did not answer at $url within $timeoutS s."
}

function Start-BoatService([string]$name, [string]$exe, [string[]]$argList, [string]$dir) {
    $log = Join-Path $Logs "$name.log"
    $p = Start-Process -FilePath $exe -ArgumentList (Join-Args $argList) -WorkingDirectory $dir `
        -NoNewWindow -PassThru -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $null = $p.Handle  # keep the handle so ExitCode is readable after exit
    Add-Content -Path $PidFile -Value $p.Id
    return $p
}

# ---------------------------------------------------------------------------------------------
New-Item -ItemType Directory -Force -Path $Logs | Out-Null

if ($Stop) {
    Say 'Stopping a previous run'
    Stop-All
    Say 'Stopped.'
    exit 0
}

$failed = $false
$procs = [ordered]@{}
try {
    # Leftovers from a run whose window was closed: they are ours, so stop them first.
    if (Test-Path $PidFile) { Note 'Cleaning up processes from a previous run'; Stop-All }

    # --- tools -----------------------------------------------------------------------------
    $py = Find-Python
    if (-not $py -and -not (Test-Path $VenvPy)) { throw 'Python 3.11 or newer was not found. Install it from python.org.' }
    $node = Get-Command node.exe -ErrorAction SilentlyContinue
    $npm  = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if (-not $node -or -not $npm) { throw 'Node.js was not found. Install Node.js 20 or newer from nodejs.org.' }
    $pgBin = Find-PgBin
    if (-not $pgBin) { throw 'PostgreSQL was not found. Install it from postgresql.org (the server does not need to be running).' }

    foreach ($svc in $Ports.Keys) {
        if (Test-Port $Ports[$svc]) {
            throw "Port $($Ports[$svc]) ($svc) is already in use. Close the program using it, or run .\run.ps1 -Stop if it is a previous run."
        }
    }

    # --- Python packages -------------------------------------------------------------------
    $reqs = @((Join-Path $Root 'backend\requirements.txt'), (Join-Path $Root 'simulator\requirements.txt'))
    $reqStamp = Join-Path $Local 'python-packages.stamp'
    $reqHash = Get-TextHash $reqs
    if (-not (Test-Path $VenvPy)) {
        Say 'Creating the Python environment (.venv), first run only'
        $extra = @($py | Select-Object -Skip 1)
        & $py[0] @extra -m venv (Join-Path $Root '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Could not create .venv' }
    }
    if (-not (Test-Path $reqStamp) -or (Get-Content $reqStamp) -ne $reqHash) {
        Say 'Installing Python packages, first run or after requirements change'
        & $VenvPy -m pip install --disable-pip-version-check -q -r $reqs[0] -r $reqs[1]
        if ($LASTEXITCODE -ne 0) { throw 'pip install failed (see above).' }
        Set-Content -Path $reqStamp -Value $reqHash
    }

    # --- npm packages ----------------------------------------------------------------------
    $front = Join-Path $Root 'frontend'
    $npmStamp = Join-Path $Local 'npm-packages.stamp'
    $lockHash = Get-TextHash @((Join-Path $front 'package-lock.json'))
    $viteJs = Join-Path $front 'node_modules\vite\bin\vite.js'
    $stale = (Test-Path $npmStamp) -and ((Get-Content $npmStamp) -ne $lockHash)
    if (-not (Test-Path $viteJs) -or $stale) {
        Say 'Installing dashboard packages (npm ci), first run or after package changes'
        Push-Location $front
        & $npm.Source ci --no-audit --no-fund
        $code = $LASTEXITCODE
        Pop-Location
        if ($code -ne 0) { throw 'npm ci failed (see above).' }
    }
    Set-Content -Path $npmStamp -Value $lockHash

    # --- PostgreSQL ------------------------------------------------------------------------
    $pgCtl = Join-Path $pgBin 'pg_ctl.exe'
    $psql  = Join-Path $pgBin 'psql.exe'
    if (-not (Test-Path (Join-Path $PgData 'PG_VERSION'))) {
        Say 'Creating a private PostgreSQL database in .local\pgdata, first run only'
        $code = Invoke-Quiet (Join-Path $pgBin 'initdb.exe') @('-D', $PgData, '-U', 'boat', '-A', 'trust', '-E', 'UTF8', '--locale=C') 'initdb'
        if ($code -ne 0) { Show-LogTail (Join-Path $Logs 'initdb.log'); throw 'initdb failed.' }
    }
    Say "Starting PostgreSQL on port $DbPort"
    $code = Invoke-Quiet $pgCtl @('-D', $PgData, '-l', (Join-Path $Logs 'postgres.log'), '-w', '-t', '30',
        '-o', "-p $DbPort -c listen_addresses=localhost", 'start') 'pg_start'
    if ($code -ne 0) {
        Show-LogTail (Join-Path $Logs 'postgres.log')
        throw "PostgreSQL did not start. If port $DbPort is taken, run: .\run.ps1 -DbPort 5434"
    }
    $exists = & $psql -h localhost -p $DbPort -U boat -d postgres -tAc "select 1 from pg_database where datname = 'boat'" 2>$null
    if ("$exists".Trim() -ne '1') {
        $code = Invoke-Quiet (Join-Path $pgBin 'createdb.exe') @('-h', 'localhost', '-p', "$DbPort", '-U', 'boat', 'boat') 'createdb'
        if ($code -ne 0) { Show-LogTail (Join-Path $Logs 'createdb.log'); throw 'createdb failed.' }
    }

    # --- settings: .env overrides, otherwise local defaults ----------------------------------
    $cfg = @{ INGEST_TOKEN = 'dev-ingest-token'; SIM_SEED = '42'; JWT_SECRET = '' }
    $envFile = Join-Path $Root '.env'
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') { $cfg[$Matches[1]] = $Matches[2].Trim().Trim('"') }
        }
    }
    if (-not $cfg.JWT_SECRET) {
        # One random secret kept in .local, so logins survive restarts and nothing guessable signs tokens.
        $secretFile = Join-Path $Local 'jwt_secret'
        if (-not (Test-Path $secretFile)) {
            $bytes = New-Object byte[] 32
            [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
            Set-Content -Path $secretFile -Value (($bytes | ForEach-Object { $_.ToString('x2') }) -join '')
        }
        $cfg.JWT_SECRET = (Get-Content $secretFile -Raw).Trim()
    }
    # Children inherit this process's environment.
    $env:DATABASE_URL  = "postgresql+psycopg://boat@localhost:$DbPort/boat"
    $env:JWT_SECRET    = $cfg.JWT_SECRET
    $env:INGEST_TOKEN  = $cfg.INGEST_TOKEN
    $env:SIM_SEED      = $cfg.SIM_SEED
    $env:SIMULATOR_URL = "http://127.0.0.1:$($Ports.simulator)"
    $env:INGEST_URL    = "http://127.0.0.1:$($Ports.backend)/ingest"
    $env:API_URL       = "http://127.0.0.1:$($Ports.backend)"
    $env:PYTHONUNBUFFERED = '1'

    # --- services --------------------------------------------------------------------------
    Say 'Starting the backend'
    $procs.backend = Start-BoatService 'backend' $VenvPy @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$($Ports.backend)") (Join-Path $Root 'backend')
    Wait-Http 'backend' "http://127.0.0.1:$($Ports.backend)/health" $procs.backend 60

    Say 'Starting the boat simulator'
    $procs.simulator = Start-BoatService 'simulator' $VenvPy @('-m', 'uvicorn', 'sim.main:app', '--host', '127.0.0.1', '--port', "$($Ports.simulator)", '--log-level', 'warning') (Join-Path $Root 'simulator')
    Wait-Http 'simulator' "http://127.0.0.1:$($Ports.simulator)/status" $procs.simulator 30

    Say 'Starting the dashboard'
    $procs.dashboard = Start-BoatService 'dashboard' $node.Source @($viteJs, '--host', '127.0.0.1', '--port', "$($Ports.dashboard)", '--strictPort') $front
    Wait-Http 'dashboard' "http://127.0.0.1:$($Ports.dashboard)/" $procs.dashboard 60

    $url = "http://localhost:$($Ports.dashboard)"
    Write-Host ''
    Write-Host '  Boat Health Console is running' -ForegroundColor Green
    Write-Host "  Dashboard : $url"
    Write-Host "  API docs  : http://localhost:$($Ports.backend)/docs"
    Write-Host '  Logins    : viewer / viewer123    operator / operator123'
    Write-Host '  Logs      : .local\logs\'
    Write-Host '  Stop      : Ctrl+C' -ForegroundColor Yellow
    Write-Host ''
    if (-not $NoBrowser) { Start-Process $url }

    # --- watch until Ctrl+C or a service dies ------------------------------------------------
    while ($true) {
        Start-Sleep -Seconds 2
        foreach ($name in $procs.Keys) {
            if ($procs[$name].HasExited) {
                Show-LogTail (Join-Path $Logs "$name.log")
                throw "$name stopped unexpectedly (exit code $($procs[$name].ExitCode))."
            }
        }
    }
}
catch {
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    $failed = $true
}
finally {
    # Runs on Ctrl+C too.
    Write-Host ''
    Say 'Stopping all services and the database'
    Stop-All
    Say 'Stopped. Data is kept in .local\pgdata.'
}
if ($failed) { exit 1 }
