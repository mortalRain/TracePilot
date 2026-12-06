#Requires -Version 7.0
[CmdletBinding()]
param([switch]$AuditIndex)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$evidence = Join-Path $root '.verify/wp-01b-2'
$launcher = (Get-Process -Id $PID).Path
try {
    New-Item -ItemType Directory -Force -Path $evidence | Out-Null
    $combinations = [ordered]@{ default = ''; agent = " -Profile 'agent'"; ui = " -Profile 'ui'"; agent_ui = " -Profile @('agent','ui')" }
    Push-Location $root
    try {
        foreach ($entry in $combinations.GetEnumerator()) {
            $name = $entry.Key
            $command = "& './scripts/tracepilot-compose.ps1' config" + $entry.Value
            $stderr = Join-Path $evidence "compose-$name.stderr"
            $json = Join-Path $evidence "compose-$name.json"
            & $launcher -NoProfile -NonInteractive -Command ($command + '; exit $LASTEXITCODE') 2> $stderr
            if ($LASTEXITCODE -ne 0 -or (Get-Item $stderr).Length -gt 0) {
                throw "G02 Compose quiet check failed or warned for $name. See local evidence."
            }
            & $launcher -NoProfile -NonInteractive -Command ($command + ' -Json; exit $LASTEXITCODE') > $json 2> $stderr
            if ($LASTEXITCODE -ne 0 -or (Get-Item $stderr).Length -gt 0) {
                throw "G02 Compose JSON check failed or warned for $name. See local evidence."
            }
        }
    } finally { Pop-Location }
    $python = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $python) { $python = Get-Command python3 -CommandType Application | Select-Object -First 1 }
    $arguments = @((Join-Path $PSScriptRoot 'validate-static.py'), $root)
    if ($AuditIndex) { $arguments += '--audit-index' }
    & $python.Source @arguments
    exit $LASTEXITCODE
} catch {
    Write-Error -ErrorAction Continue $_
    exit 1
}
