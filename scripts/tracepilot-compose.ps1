#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('config', 'pull', 'up', 'stop')]
    [string]$Action,
    [ValidateSet('agent', 'ui')]
    [string[]]$Profile = @(),
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
if ($Json -and $Action -ne 'config') { throw '-Json requires config.' }

$root = Split-Path $PSScriptRoot -Parent
$demo = Join-Path $root 'infra/otel-demo'
$upstream = Join-Path $demo 'upstream'
$upstreamEnv = Join-Path $upstream '.env'
$localEnv = Join-Path $demo '.env.tracepilot'
$docker = (Get-Command docker -CommandType Application | Select-Object -First 1).Source
$start = [Diagnostics.ProcessStartInfo]::new($docker)
$start.UseShellExecute = $false
$start.WorkingDirectory = $root

# Compose gives shell variables precedence over both env files.
foreach ($key in @($start.Environment.Keys)) {
    if ($key -match '^COMPOSE_' -or $key -eq 'DOCKER_DEFAULT_PLATFORM') {
        [void]$start.Environment.Remove($key)
    }
}
foreach ($file in @($upstreamEnv, $localEnv)) {
    foreach ($line in Get-Content -LiteralPath $file) {
        if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=') {
            [void]$start.Environment.Remove($Matches[1])
        }
    }
}

$arguments = @('compose', '-p', 'tracepilot',
    '--env-file', $upstreamEnv, '--env-file', $localEnv,
    '-f', (Join-Path $upstream 'compose.yaml'),
    '-f', (Join-Path $demo 'compose.tracepilot.yaml'))
foreach ($value in $Profile) { $arguments += @('--profile', $value) }
$arguments += $Action
switch ($Action) {
    'config' {
        if ($Json) { $arguments += @('--format', 'json') }
        else { $arguments += '--quiet' }
    }
    'up' { $arguments += @('-d', '--no-build') }
}
foreach ($argument in $arguments) { $start.ArgumentList.Add($argument) }

$start.RedirectStandardOutput = $true
$start.RedirectStandardError = $true
$process = [Diagnostics.Process]::Start($start)
try {
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    if ($stderr.Result) { [Console]::Error.Write($stderr.Result) }
    if ($stdout.Result) { Write-Output $stdout.Result }
    exit $process.ExitCode
} finally { $process.Dispose() }
