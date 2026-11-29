[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PythonExe,
    [Parameter(Mandatory)][string]$QnnRuntime,
    [string]$VcVars,
    [switch]$ThroughGate1
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$root = Split-Path -Parent $PSScriptRoot
$python = (Resolve-Path -LiteralPath $PythonExe).Path
$runtime = (Resolve-Path -LiteralPath $QnnRuntime).Path
$runId = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') + '-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
$run = Join-Path $root "mission_lab\runs\$runId"
$trust = Join-Path $env:LOCALAPPDATA "HolomorphicEdgeX1P\trust\$runId"
$chain = Join-Path $run 'jovin.jsonl'
$key = Join-Path $trust 'jovin.key'
$head = Join-Path $trust 'trusted-head.json'
$report = Join-Path $run 'gate0\gate0.json'
$receipts = @('--root', $root, '--chain', $chain, '--key', $key, '--head', $head)

function Invoke-Checked([string[]]$Arguments) {
    & $python @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Native command failed with exit $LASTEXITCODE ($($Arguments[1]))"
    }
}

Push-Location -LiteralPath $root
try {
    $buildArguments = @('-B', 'tools/build_gate0.py', '--qnn-runtime', $runtime)
    if ($VcVars) {
        $buildArguments += '--vcvars', (Resolve-Path -LiteralPath $VcVars).Path
    }
    if ($ThroughGate1) {
        $buildArguments += '--with-gate1'
    }
    Invoke-Checked $buildArguments

    [void][IO.Directory]::CreateDirectory($run)
    [void][IO.Directory]::CreateDirectory($trust)
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $rule = [Security.AccessControl.FileSystemAccessRule]::new(
        $identity, 'FullControl', 'ContainerInherit, ObjectInherit', 'None', 'Allow'
    )
    $acl.AddAccessRule($rule)
    Set-Acl -LiteralPath $trust -AclObject $acl

    Invoke-Checked @('-B', '-m', 'jovin', 'init-key', '--key', $key)
    Invoke-Checked (@('-B', '-m', 'jovin', 'enroll') + $receipts)
    & $python -B tools/run_gate0.py --root $root --out (Split-Path -Parent $report) --qnn-runtime $runtime
    $captureStatus = $LASTEXITCODE
    if ($captureStatus -gt 1 -or -not (Test-Path -LiteralPath $report -PathType Leaf)) {
        throw "Gate 0 capture did not produce a complete report. Evidence directory $run"
    }
    & $python -B -m jovin record @receipts --gate 0 --report $report
    $recordStatus = $LASTEXITCODE
    if ($recordStatus -ne $captureStatus) {
        throw "Gate 0 capture and signed transition disagree. Evidence directory $run"
    }
    if ($ThroughGate1 -and $captureStatus -eq 0) {
        $gate1 = Join-Path $run 'gate1'
        $gate1Report = Join-Path $gate1 'gate1.json'
        & $python -B tools/run_gate1.py --root $root --out $gate1 --gate0-report $report --qnn-runtime $runtime
        $captureStatus = $LASTEXITCODE
        if ($captureStatus -gt 1 -or -not (Test-Path -LiteralPath $gate1Report -PathType Leaf)) {
            throw "Gate 1 capture did not produce a complete report. Evidence directory $run"
        }
        & $python -B -m jovin record @receipts --gate 1 --report $gate1Report
        if ($LASTEXITCODE -ne $captureStatus) {
            throw "Gate 1 capture and signed transition disagree. Evidence directory $run"
        }
    }
    Invoke-Checked (@('-B', '-m', 'jovin', 'replay') + $receipts)
    Invoke-Checked @('-B', 'tools/package_gate0.py', '--run', $run, '--key', $key, '--head', $head)
    Invoke-Checked @('-B', 'tools/package_gate0.py', '--verify-only', '--run', $run, '--key', $key, '--head', $head)
    Write-Output "Evidence directory $run"
    Write-Output "Private replay material $trust"
    exit $captureStatus
} finally {
    Pop-Location
}
