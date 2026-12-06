#Requires -Version 7.0
[CmdletBinding()]
param([switch]$AuditIndex)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$evidence = Join-Path $root '.verify/wp-01b-3'
$launcher = (Get-Process -Id $PID).Path
try {
    New-Item -ItemType Directory -Force -Path $evidence | Out-Null
    $combinations = [ordered]@{ default = ''; agent = " -Profile 'agent'"; ui = " -Profile 'ui'"; agent_ui = " -Profile @('agent','ui')" }
    $models = [ordered]@{}
    Push-Location $root
    try {
        foreach ($entry in $combinations.GetEnumerator()) {
            $name = $entry.Key
            $command = "& './scripts/tracepilot-compose.ps1' config" + $entry.Value
            $quiet = @(& $launcher -NoProfile -NonInteractive -Command ($command + '; exit $LASTEXITCODE') 2>&1)
            if ($LASTEXITCODE -ne 0 -or $quiet.Count) {
                throw "G15 Compose quiet check failed or warned for $name."
            }
            $rendered = @(& $launcher -NoProfile -NonInteractive -Command ($command + ' -Json; exit $LASTEXITCODE') 2>&1)
            if ($LASTEXITCODE -ne 0 -or @($rendered | Where-Object { $_ -is [Management.Automation.ErrorRecord] }).Count) {
                throw "G15 Compose JSON check failed or warned for $name."
            }
            try { $models[$name] = ($rendered -join [Environment]::NewLine) | ConvertFrom-Json -AsHashtable }
            catch { throw "G15 invalid Compose JSON for $name." }
        }
    } finally { Pop-Location }
    $python = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $python) { $python = Get-Command python3 -CommandType Application | Select-Object -First 1 }
    $arguments = @((Join-Path $PSScriptRoot 'validate-static.py'), $root)
    if ($AuditIndex) { $arguments += '--audit-index' }
    $models | ConvertTo-Json -Depth 100 -Compress | & $python.Source @arguments
    exit $LASTEXITCODE
} catch {
    Write-Error -ErrorAction Continue $_.Exception.Message
    exit 1
}
