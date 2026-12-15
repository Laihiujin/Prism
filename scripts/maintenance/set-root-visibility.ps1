param([switch]$Show)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
# Only change these root entries; never recurse into source or runtime data.
$entries = @(
  '.cache', '.cleanup-archive', '.github', '.husky', 'config', 'deploy',
  'logs', 'node_modules', 'output', 'prism_components', 'prismenv',
  'runtime-data', 'tmp', 'tools', '.env', '.gitignore', '.gitmodules',
  '.lintstagedrc.cjs', 'AGENT.md', 'bootstrap.py', 'ecosystem.config.js',
  'env.example', 'package.json', 'package-lock.json', 'pnpm-lock.yaml',
  'prism_cli.py', 'pyproject.toml', 'requirements.txt', 'requirements-dev.txt',
  'start-mac.sh', 'stop.sh'
)
foreach ($entry in $entries) {
  $target = Join-Path $root $entry
  if (-not (Test-Path -LiteralPath $target)) { continue }
  $item = Get-Item -LiteralPath $target -Force
  if ($Show) {
    $item.Attributes = $item.Attributes -band (-bnot [IO.FileAttributes]::Hidden)
  } else {
    $item.Attributes = $item.Attributes -bor [IO.FileAttributes]::Hidden
  }
}
Write-Host $(if ($Show) { 'Engineering files are visible.' } else { 'Root folder uses the simplified view.' })
