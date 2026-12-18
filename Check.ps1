param([ValidateSet('tests','demo','visitor','faults','package')][string]$Action='tests', [string]$JudgeZip)
$ErrorActionPreference = 'Stop'
$stateRoot = Join-Path $PSScriptRoot '.runtime'
if (-not $env:AIRORDER_DATA) { $env:AIRORDER_DATA = Join-Path $stateRoot 'airorder' }
if (-not $env:AIRORDER_FIBER_DIR) { $env:AIRORDER_FIBER_DIR = Join-Path $stateRoot 'devnet' }
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = Join-Path $stateRoot 'audio-deps'
if ($Action -ne 'package' -and (-not (Test-Path (Join-Path $env:PYTHONPATH 'numpy')) -or -not (Test-Path (Join-Path $env:PYTHONPATH 'imageio_ffmpeg')))) {
    python -m pip install --disable-pip-version-check --target $env:PYTHONPATH -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE) { throw 'Audio dependency installation failed.' }
}
if ($Action -in @('demo','visitor','package')) {
    $browserDeps = Join-Path $stateRoot 'browser-deps'
    if (-not (Test-Path (Join-Path $browserDeps 'playwright'))) {
        python -m pip install --target $browserDeps 'playwright==1.56.0'
        if ($LASTEXITCODE) { throw 'Browser test dependency installation failed.' }
    }
    $env:PYTHONPATH = $env:PYTHONPATH + [IO.Path]::PathSeparator + $browserDeps
}
$runFolder = Join-Path $stateRoot ('checks/' + $Action + '-' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss-fff'))
switch ($Action) {
    'tests' { python -m unittest discover -v -s $PSScriptRoot -p 'test_*.py' }
    'demo' {
        python (Join-Path $PSScriptRoot 'ops/acceptance.py') $runFolder
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
        python (Join-Path $PSScriptRoot 'run.py') export (Join-Path $runFolder 'judge') --proof (Join-Path $runFolder 'campaign-test.json')
        Write-Output "Demo artifacts in $runFolder"
    }
    'visitor' {
        python (Join-Path $PSScriptRoot 'ops/acceptance.py') $runFolder --visitor
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
        python (Join-Path $PSScriptRoot 'ops/verify_receipts.py') (Join-Path $runFolder 'visitor-receipts.json') --out (Join-Path $runFolder 'node-audit.json')
        Write-Output "Visitor booking evidence in $runFolder"
    }
    'faults' { python (Join-Path $PSScriptRoot 'ops/failure_cases.py') $runFolder }
    'package' {
        if (-not $JudgeZip) {
            python (Join-Path $PSScriptRoot 'demo.py') --build
            if ($LASTEXITCODE) { exit $LASTEXITCODE }
            $JudgeZip = Join-Path $stateRoot 'judge.zip'
        }
        python (Join-Path $PSScriptRoot 'ops/verify_judge.py') $JudgeZip
    }
}
exit $LASTEXITCODE
