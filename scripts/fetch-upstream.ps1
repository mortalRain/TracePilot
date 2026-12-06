#Requires -Version 7.0
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$demo = Join-Path $root 'infra/otel-demo'
$upstream = Join-Path $demo 'upstream'
$version = (Get-Content -Raw (Join-Path $root 'infra/versions.lock.json') | ConvertFrom-Json -AsHashtable).upstream

function Invoke-GitChecked {
    param([string[]]$Arguments)
    $result = & git @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Git failed ($LASTEXITCODE) while checking upstream." }
    $result
}

if (-not (Test-Path -LiteralPath $upstream)) {
    Invoke-GitChecked -Arguments @('clone', '--branch', $version.tag, '--depth', '1', '--', $version.repository, $upstream)
}
if (-not (Test-Path -LiteralPath (Join-Path $upstream '.git'))) { throw 'Invalid upstream checkout.' }
$head = Invoke-GitChecked -Arguments @('-C', $upstream, 'rev-parse', 'HEAD')
$tag = Invoke-GitChecked -Arguments @('-C', $upstream, 'rev-parse', "$($version.tag)^{commit}")
$remote = Invoke-GitChecked -Arguments @('-C', $upstream, 'remote', 'get-url', 'origin')
$dirty = Invoke-GitChecked -Arguments @('-C', $upstream, 'status', '--porcelain', '--untracked-files=all')
if ($head -cne $version.commit -or $tag -cne $version.commit -or $remote -cne $version.repository -or $dirty) {
    throw 'Upstream checkout is dirty or differs from its version lock.'
}
foreach ($entry in $version.blobs.GetEnumerator()) {
    $blob = Invoke-GitChecked -Arguments @('-C', $upstream, 'rev-parse', "HEAD:$($entry.Key)")
    if ($blob -cne $entry.Value) { throw "Locked upstream blob mismatch for $($entry.Key)." }
}

$localEnv = Join-Path $demo '.env.tracepilot'
if (-not (Test-Path -LiteralPath $localEnv)) {
    $example = Get-Content -Raw -LiteralPath (Join-Path $demo '.env.tracepilot.example')
    foreach ($placeholder in 'GENERATE_LOCAL_DEMO_DB_PASSWORD', 'GENERATE_LOCAL_AGENT_DB_PASSWORD', 'GENERATE_LOCAL_GRAFANA_PASSWORD') {
        $bytes = [byte[]]::new(32)
        [Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
        $example = $example.Replace($placeholder, [Convert]::ToHexString($bytes).ToLowerInvariant())
    }
    # Exclusive creation prevents overwriting credentials created by another invocation.
    $stream = [IO.File]::Open($localEnv, [IO.FileMode]::CreateNew)
    try {
        $writer = [IO.StreamWriter]::new($stream)
        try { $writer.Write($example) } finally { $writer.Dispose() }
    } finally { $stream.Dispose() }
}
Write-Output "Upstream $($version.tag) verified at $head."
