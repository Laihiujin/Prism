param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Args
)

$ErrorActionPreference = "Stop"

$appRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$manifestPath = Join-Path $appRoot 'runtime-data\runtime-manifest.json'
$manifest = if (Test-Path $manifestPath) { Get-Content $manifestPath -Raw | ConvertFrom-Json } else { $null }
$hermesRoot = if ($manifest.environment.PRISM_HERMES_SOURCE) { $manifest.environment.PRISM_HERMES_SOURCE } else { Join-Path $appRoot 'tools\hermes-agent' }
$hermesHome = if ($env:PRISM_HERMES_HOME) { $env:PRISM_HERMES_HOME } else { Join-Path $appRoot 'runtime-data\hermes-home' }
$pythonExe = if ($env:PRISM_HERMES_PYTHON -and (Test-Path $env:PRISM_HERMES_PYTHON)) {
    $env:PRISM_HERMES_PYTHON
} elseif ($manifest.environment.PRISM_HERMES_PYTHON) { $manifest.environment.PRISM_HERMES_PYTHON }
else { Join-Path $appRoot 'runtime-data\envs\components\hermes\python.exe' }

if (-not (Test-Path $pythonExe)) {
    throw "Hermes is not installed yet. Run scripts\hermes\setup-local-hermes.ps1 first."
}

New-Item -ItemType Directory -Force -Path $hermesHome | Out-Null

$env:HERMES_HOME = $hermesHome
$env:HERMES_RUNTIME_DIR = Join-Path $hermesHome "tools"
$env:HERMES_GATEWAY_LOCK_DIR = Join-Path $hermesHome "gateway-locks"
# CLI 要删掉这个变量（unset）。不要写成空字符串：空字符串会让 hermes 回退到
# 官方桌面 AppData。PM2 的 dashboard 则必须把它设成项目 Hermes home，见 ecosystem。
Remove-Item Env:HERMES_INSTALL_ROOT -ErrorAction SilentlyContinue
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:HERMES_WEBUI_AGENT_DIR = $hermesRoot
$existingPythonPath = @()
foreach ($entry in ($env:PYTHONPATH -split [IO.Path]::PathSeparator)) {
    if ($entry -and ($entry -ne $hermesRoot)) {
        $existingPythonPath += $entry
    }
}
$env:PYTHONPATH = (@($hermesRoot) + $existingPythonPath) -join [IO.Path]::PathSeparator

$gitBashCandidates = @(
    (Join-Path $appRoot "tools\git\bin\bash.exe"),
    (Join-Path $appRoot "tools\git\usr\bin\bash.exe"),
    (Join-Path $env:ProgramFiles "Git\bin\bash.exe"),
    (Join-Path $env:ProgramFiles "Git\usr\bin\bash.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Git\bin\bash.exe")
)

foreach ($candidate in $gitBashCandidates) {
    if ($candidate -and (Test-Path $candidate)) {
        $env:HERMES_GIT_BASH_PATH = $candidate
        break
    }
}

Push-Location $hermesRoot
try {
    $escapedHermesRoot = $hermesRoot.Replace('\', '\\')
    $bootstrap = "import runpy, sys; sys.path.insert(0, r'$escapedHermesRoot'); runpy.run_module('hermes_cli.main', run_name='__main__')"
    & $pythonExe -c $bootstrap @Args
} finally {
    Pop-Location
}
