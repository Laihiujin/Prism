# Prism background launcher.
# Contract: always write a diagnosable line to logs\startup.log (or startup-error.log)
# and always exit with a meaningful code. Never exit silently.
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir 'startup.log'
$errLog = Join-Path $logDir 'startup-error.log'

$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'

# Log writes go through .NET with a BOM-less encoder. Set-Content/Add-Content with
# -Encoding UTF8 on Windows PowerShell 5.1 stamp a BOM onto a zero-length file,
# which surfaced as a stray "锘?" ahead of the first log line.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Write-StartupLog([string]$message) {
    $line = ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message)
    try { [System.IO.File]::AppendAllText($outLog, $line + "`r`n", $utf8NoBom) } catch { }
    Write-Host $line
}

function Write-StartupError([string]$message) {
    $line = ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $message)
    try { [System.IO.File]::AppendAllText($errLog, $line + "`r`n", $utf8NoBom) } catch { }
    Write-Host $line -ForegroundColor Red
}

# Reset per-run logs so a previous failure cannot masquerade as this run's result.
try { [System.IO.File]::WriteAllText($outLog, '', $utf8NoBom) } catch { }
try { [System.IO.File]::WriteAllText($errLog, '', $utf8NoBom) } catch { }

$commandArgs = if ($Args.Count) { @($Args) } else { @('start') }
if ($commandArgs[0] -eq 'full') { $commandArgs[0] = 'start' }

$hash = [Security.Cryptography.SHA256]::Create()
$key = ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($root)))).Replace('-', '')
$hash.Dispose()

# Prefer a named OS mutex with an abandoned-mutex check. Opening the existing
# mutex before creating one lets us detect and recover a previous process that
# crashed while holding it (WaitOne then throws AbandonedMutexException).
$mutexName = "Local\Prism.Start.$key"
$createdNew = $false
$mutex = [Threading.Mutex]::new($false, $mutexName, [ref]$createdNew)
$acquired = $false
try {
    $acquired = $mutex.WaitOne(0)
} catch [Threading.AbandonedMutexException] {
    # The previous holder died without releasing; we now own it.
    $acquired = $true
    Write-StartupLog 'recovered a lock left by a previous crashed launcher'
}
if (-not $acquired) {
    Write-StartupLog 'another start is already running; nothing to do'
    $mutex.Dispose()
    exit 0
}

try {
    Write-StartupLog ("launch mode: " + ($commandArgs -join ' '))

    $node = & (Join-Path $PSScriptRoot 'ensure-node.ps1')
    if (-not $node -or -not (Test-Path -LiteralPath $node)) {
        throw "Node.js runtime not found (ensure-node.ps1 returned '$node')"
    }
    Write-StartupLog ("node: " + $node)
    $env:PATH = (Split-Path -Parent $node) + ';' + $env:PATH

    $runtimeScript = Join-Path $PSScriptRoot 'runtime\ensure-runtime.cjs'
    if (-not (Test-Path -LiteralPath $runtimeScript)) {
        throw "missing runtime entry: $runtimeScript"
    }

    # Start the runtime through .NET directly. Start-Process -RedirectStandardOutput
    # is unreliable here: on Windows PowerShell 5.1 its ExitCode comes back empty
    # and array -ArgumentList can be mis-quoted, which is exactly how this launcher
    # used to fail with zero diagnostics.
    $launchArgs = @($runtimeScript) + $commandArgs
    $quotedArgs = ($launchArgs | ForEach-Object {
        if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }) -join ' '
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $node
    $psi.Arguments = $quotedArgs
    $psi.WorkingDirectory = $root
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($key in @($psi.EnvironmentVariables.Keys)) { if ($null -eq $psi.EnvironmentVariables[$key]) { $psi.EnvironmentVariables.Remove($key) } }

    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $psi
    [void]$process.Start()
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    $exitCode = $process.ExitCode

    # Stream the child's output into our logs so nothing is lost.
    foreach ($chunk in @($stdout.Result, $stderr.Result)) {
        if ($chunk) {
            foreach ($line in ($chunk -split "`r?`n")) {
                if ($line.Trim()) { Write-StartupLog $line }
            }
        }
    }
    $process.Dispose()

    if ($exitCode -ne 0) {
        Write-StartupError "Prism startup failed (exit $exitCode)"
        if (-not $stdout.Result -and -not $stderr.Result) {
            Write-StartupError 'the runtime produced no output; see runtime-data\installation.log'
        }
        exit $exitCode
    }

    Write-StartupLog 'startup command completed'
    if ($commandArgs[0] -in @('start', 'bootstrap') -and $commandArgs -notcontains '--check') {
        Write-StartupLog 'opening http://localhost:3000'
        Start-Process 'http://localhost:3000'
    }
    exit 0
} catch {
    Write-StartupError ($_.Exception.Message)
    try { [System.IO.File]::AppendAllText($errLog, ($_ | Out-String), $utf8NoBom) } catch { }
    exit 1
} finally {
    try { $mutex.ReleaseMutex() } catch { }
    $mutex.Dispose()
}
