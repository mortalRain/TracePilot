#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('config', 'pull', 'up', 'stop', 'build', 'test-build', 'test')]
    [string]$Action,
    [ValidateSet('agent', 'ui')]
    [string[]]$Profile = @(),
    [ValidateSet('agent-db','agent-api','agent-worker','agent-gateway')]
    [string[]]$AgentService = @(),
    [switch]$AgentOnly,
    [switch]$WithAgent,
    [switch]$Json
)

$ErrorActionPreference = 'Stop'
$withAgentServices = @('ad','astronomy-db','cart','checkout','currency','email','flagd','frontend',
    'frontend-proxy','image-provider','jaeger','loki','otel-collector','payment','product-catalog',
    'prometheus','quote','recommendation','shipping','valkey-cart','agent-db','agent-api','agent-worker','agent-gateway')
if ($AgentOnly -and $WithAgent) { throw 'AgentOnly and WithAgent are mutually exclusive.' }
if ($WithAgent -and ($Profile -or $AgentService -or $Action -notin 'config','up','stop')) {
    throw 'WithAgent accepts config, up, or stop and selects the approved profiles and services.'
}
if ($Json -and $Action -ne 'config') { throw '-Json requires config.' }

if (-not $AgentOnly -and ($AgentService -or $Action -in 'build','test-build','test')) {
    throw 'Agent service options require -AgentOnly.'
}
if ($AgentOnly) {
    if ($Profile) { throw 'Agent-only commands select their own profile.' }
    if ($Action -in 'up','stop' -and -not $AgentService) { throw 'Specify Agent service names.' }
    if ($Action -in 'build','test-build','test' -and $AgentService) { throw 'Build and pull targets are fixed.' }
    if ($Action -eq 'pull' -and ($AgentService | Where-Object {$_ -notin 'agent-db','agent-gateway'})) {
        throw 'Only locked database and gateway images can be pulled.'
    }
}
if ($AgentOnly -or $WithAgent) {
    if ($env:DOCKER_HOST -or (docker context show) -ne 'desktop-linux') {
        throw 'Expected Docker Desktop Linux context.'
    }
    $endpoint = docker context inspect desktop-linux --format '{{.Endpoints.docker.Host}}'
    if ($endpoint -ne 'npipe:////./pipe/dockerDesktopLinuxEngine') { throw 'Unexpected Engine endpoint.' }
    if ($Action -in 'up','build','pull','test-build','test') {
        $engineOs = docker info --format '{{.OSType}}'
        if ($LASTEXITCODE -ne 0 -or $engineOs -ne 'linux') { throw 'Docker Desktop Linux Engine is not ready.' }
        $hostFree = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory * 1KB
        $engineMemory = docker info --format '{{.MemTotal}}'
        if ($LASTEXITCODE -ne 0 -or $hostFree -lt 2GB -or [long]$engineMemory -lt 5.5GB) {
            throw 'Agent runtime memory gate failed.'
        }
        if ((Get-PSDrive D).Free -lt 2GB) { throw 'Insufficient workspace disk headroom.' }
        if ($Action -eq 'up' -and $WithAgent) {
            $active = @(docker ps --filter 'label=com.docker.compose.project=tracepilot' -q)
            if ($LASTEXITCODE -ne 0 -or $active.Count) { throw 'WithAgent startup requires its project to be stopped.' }
            $ports = 18080,18081,16686,19090
            if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
                Where-Object {$_.Port -in $ports}) { throw 'A reserved TracePilot host port is occupied.' }
        }
        if ($Action -eq 'up' -and $AgentService -contains 'agent-gateway') {
            $gatewayRunning = docker ps --filter 'label=com.docker.compose.project=tracepilot' --filter 'label=com.docker.compose.service=agent-gateway' -q
            if ($LASTEXITCODE -ne 0) { throw 'Agent Gateway ownership check failed.' }
            if (-not $gatewayRunning -and ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | Where-Object Port -EQ 18081)) {
                throw 'Agent Gateway loopback port 18081 is occupied.'
            }
        }
    }
}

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
    if ($key -match '^COMPOSE_' -or $key -in 'DOCKER_DEFAULT_PLATFORM','DEEPSEEK_API_KEY') {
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
if ($AgentOnly -or $WithAgent) {
    $arguments += @('-f', (Join-Path $demo 'compose.agent.yaml'), '--profile', 'agent')
}
if ($WithAgent) {
    $arguments += @('-f', (Join-Path $demo 'compose.agent.telemetry.yaml'))
}
foreach ($value in $Profile) { $arguments += @('--profile', $value) }
if ($Action -in 'build','test-build') { $arguments += @('--progress','plain') }
if ($Action -in 'test-build','test') {
    $arguments += @('-f',(Join-Path $demo 'compose.agent.test.yaml'))
}
if ($Action -eq 'test') {
    $active = @(docker ps --filter 'label=com.docker.compose.project=tracepilot' --format '{{.Names}}')
    if ($LASTEXITCODE -ne 0 -or $active.Count -ne 1 -or $active[0] -ne 'tracepilot-agent-db') {
        throw 'Isolated integration tests require only the Agent DB to be running.'
    }
}
$arguments += switch ($Action) {
    'test-build' { 'build' }
    'test' { 'run' }
    default { $Action }
}
switch ($Action) {
    'config' {
        if ($Json) { $arguments += @('--format', 'json') }
        else { $arguments += '--quiet' }
    }
    'up' {
        $arguments += @('-d', '--no-build')
        if ($AgentOnly) { $arguments += @('--pull','never') + $AgentService }
        if ($WithAgent) { $arguments += @('--pull','never') + $withAgentServices }
    }
    'stop' {
        if ($AgentOnly) { $arguments += $AgentService }
        if ($WithAgent) { $arguments += $withAgentServices }
    }
    'pull' {
        if ($AgentOnly) {
            if ($AgentService) { $arguments += $AgentService }
            else { $arguments += @('agent-db','agent-gateway') }
        }
    }
    { $_ -in 'build','test-build' } { $arguments += 'agent-api' }
    'test' {
        $arguments += @('--no-deps','--rm','-T','--pull','never','agent-api','sh','-ec',
            'pytest -q -p no:cacheprovider --cov=tracepilot --cov-report=term --cov-report=json:/tmp/coverage.json; cat /tmp/coverage.json')
    }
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
    if ($stdout.Result -and $process.ExitCode -eq 0) {
        if ($Action -eq 'config' -and $Json) {
            $model = ConvertFrom-Json -InputObject $stdout.Result -AsHashtable
            foreach ($service in $model.services.Values) {
                if ($service.environment -and $service.environment.Contains('DEEPSEEK_API_KEY')) {
                    $service.environment['DEEPSEEK_API_KEY'] = '[redacted]'
                }
            }
            Write-Output ($model | ConvertTo-Json -Depth 90)
        } else {
            Write-Output $stdout.Result
        }
    }
    exit $process.ExitCode
} finally { $process.Dispose() }
