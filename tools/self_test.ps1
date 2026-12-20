# Runs the built program's own build checks (editor and FX builder) and fails if either reports a problem.
#   pwsh tools/self_test.ps1 -Program dist/Anim2D.exe -Output selftest
param(
    [Parameter(Mandatory = $true)][string]$Program,
    [string]$Output = "selftest"
)
$ErrorActionPreference = "Stop"
$env:QT_QPA_PLATFORM = "offscreen"
$program = (Resolve-Path $Program).Path
$failed = $false

foreach ($mode in @("editor", "fx")) {
    $dir = Join-Path $Output $mode
    New-Item -ItemType Directory -Force $dir | Out-Null
    $arguments = @("--self-test", (Resolve-Path $dir).Path)
    if ($mode -eq "fx") { $arguments = @("--fx-builder") + $arguments }
    # A windowed program: wait for it explicitly, with a time limit.
    $process = Start-Process -FilePath $program -ArgumentList $arguments -PassThru -NoNewWindow
    $null = $process.Handle  # keep the handle, or ExitCode reads as empty after WaitForExit
    if (-not $process.WaitForExit(300000)) {
        $process.Kill()
        Write-Host "::error::$mode self-test timed out"
        $failed = $true
        continue
    }
    $report = Join-Path $dir "report.json"
    if (-not (Test-Path $report)) {
        Write-Host "::error::$mode self-test wrote no report (exit code $($process.ExitCode))"
        $failed = $true
        continue
    }
    $result = Get-Content $report -Raw | ConvertFrom-Json
    if ($process.ExitCode -ne 0 -or -not $result.ok) {
        Write-Host "::error::$mode self-test failed"
        Get-Content $report
        $failed = $true
    } else {
        Write-Host "$mode self-test passed"
    }
}
# anim2d-cli.exe (the AI assistants' command line and stdio bridge), when it was built next to the program:
# --new starts a hidden Anim2D of its own from this build (never an editor that happens to be open), runs a
# command through it, and stops it when the command ends.
$cli = Join-Path (Split-Path $program) "anim2d-cli.exe"
if (Test-Path $cli) {
    $env:ANIM2D_PROGRAM = $program  # the build under test, not another Anim2D next to it
    $out = & $cli --new --json run add_bone parent=root name=selftest y=10 length=20 2>&1 | Out-String
    $code = $LASTEXITCODE
    Remove-Item Env:ANIM2D_PROGRAM
    if ($code -ne 0 -or $out -notmatch '"ok": true') {
        Write-Host "::error::anim2d-cli self-test failed (exit code $code)"
        Write-Host $out
        $failed = $true
    } else {
        Write-Host "anim2d-cli self-test passed"
    }
}
if ($failed) { exit 1 }
