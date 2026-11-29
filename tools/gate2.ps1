[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PythonExe,
    [Parameter(Mandatory)][string]$RunId,
    [Parameter(Mandatory)][string]$Gate1Seal,
    [string]$VcVars
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
if ($RunId -cnotmatch '^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$') {
    throw 'Supply the identifier of the sealed Gate 1 run'
}
$root = Split-Path -Parent $PSScriptRoot
$python = (Resolve-Path -LiteralPath $PythonExe).Path
$originalSeal = (Resolve-Path -LiteralPath $Gate1Seal).Path
$run = (Resolve-Path -LiteralPath (Join-Path $root "mission_lab\runs\$RunId")).Path
$trust = (Resolve-Path -LiteralPath (Join-Path $env:LOCALAPPDATA "HolomorphicEdgeX1P\trust\$RunId")).Path
$chain = Join-Path $run 'jovin.jsonl'
$key = Join-Path $trust 'jovin.key'
$head = Join-Path $trust 'trusted-head.json'
$predecessor = Join-Path $run 'gate1\gate1.json'
$receipts = @('--root', $root, '--chain', $chain, '--key', $key, '--head', $head)
$gate2 = Join-Path $run 'gate2'
if (Test-Path -LiteralPath $gate2) {
    $gate2 = Join-Path $run ('gate2-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
}
$report = Join-Path $gate2 'gate2.json'

function Invoke-Native([string[]]$Arguments) {
    & $python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Native command failed with exit $LASTEXITCODE ($($Arguments[1]))"
    }
}

Push-Location -LiteralPath $root
try {
    $build = @('-B', 'tools/build_gate2.py')
    if ($VcVars) {
        $build += '--vcvars', (Resolve-Path -LiteralPath $VcVars).Path
    }
    Invoke-Native $build
    $transition = & $python -B -m jovin advance-source @receipts --predecessor-seal $originalSeal
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not validate the Gate 1 publication and enroll the Gate 2 source'
    }
    Write-Output $transition
    $identity = ($transition | ConvertFrom-Json).gate1_receipt_sha256
    & $python -B tools/run_gate2.py --root $root --out $gate2 --gate1-report $predecessor --gate1-receipt-sha256 $identity
    $captureStatus = $LASTEXITCODE
    if ($captureStatus -gt 1 -or -not (Test-Path -LiteralPath $report -PathType Leaf)) {
        throw "Gate 2 capture did not produce a complete report. Evidence directory $gate2"
    }
    & $python -B -m jovin record @receipts --gate 2 --report $report
    if ($LASTEXITCODE -ne $captureStatus) {
        throw "Gate 2 capture and signed transition disagree. Evidence directory $gate2"
    }
    Invoke-Native (@('-B', '-m', 'jovin', 'replay') + $receipts)
    Invoke-Native @('-B', 'tools/package_gate0.py', '--run', $run, '--key', $key, '--head', $head)
    Invoke-Native @('-B', 'tools/package_gate0.py', '--verify-only', '--run', $run, '--key', $key, '--head', $head)
    Write-Output "Evidence directory $gate2"
    exit $captureStatus
} finally {
    Pop-Location
}
