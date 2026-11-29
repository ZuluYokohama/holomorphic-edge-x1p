[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PythonExe,
    [Parameter(Mandatory)][string]$RunId,
    [Parameter(Mandatory)][string]$Gate2Seal
)

$ErrorActionPreference = 'Stop'
if ($RunId -cnotmatch '^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$') {
    throw 'Supply the identifier of the passing Gate 2 run'
}
$root = Split-Path -Parent $PSScriptRoot
$python = (Resolve-Path -LiteralPath $PythonExe).Path
$seal = (Resolve-Path -LiteralPath $Gate2Seal).Path
$run = (Resolve-Path -LiteralPath (Join-Path $root "mission_lab\runs\$RunId")).Path
$trust = (Resolve-Path -LiteralPath (Join-Path $env:LOCALAPPDATA "HolomorphicEdgeX1P\trust\$RunId")).Path
$chain = Join-Path $run 'jovin.jsonl'
$key = Join-Path $trust 'jovin.key'
$head = Join-Path $trust 'trusted-head.json'
$report = Join-Path $run 'gate3\gate3.json'
$receiptArgs = @('--root', $root, '--chain', $chain, '--key', $key, '--head', $head)

function Invoke-Native([string[]]$Arguments) {
    & $python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Gate 3 native command failed with exit $LASTEXITCODE ($($Arguments[1]))"
    }
}

Push-Location -LiteralPath $root
try {
    $null = Get-Item -LiteralPath 'fixtures\gate3\manifest.json' -ErrorAction Stop
    $lastReceipt = Get-Content -LiteralPath $chain -Tail 1 | ConvertFrom-Json
    if ($lastReceipt.body.kind -ne 'gate' -or $lastReceipt.body.gate -ne 3 -or $lastReceipt.body.status -ne 'pass') {
        Invoke-Native (@('-B', '-m', 'jovin', 'advance-source') + $receiptArgs + @('--predecessor-seal', $seal))
        Invoke-Native @('-B', '-u', 'tools/run_gate3.py', '--run', $run)
        Invoke-Native (@('-B', '-m', 'jovin', 'record') + $receiptArgs + @('--gate', '3', '--report', $report))
    }
    Invoke-Native @('-B', 'tools/package_gate0.py', '--run', $run, '--key', $key, '--head', $head)
    Invoke-Native @('-B', 'tools/package_gate0.py', '--verify-only', '--run', $run, '--key', $key, '--head', $head)
} finally {
    Pop-Location
}
