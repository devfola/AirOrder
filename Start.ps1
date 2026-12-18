param([switch]$AppOnly, [switch]$Restart)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$stateRoot = Join-Path $projectRoot '.runtime'
if (-not $env:AIRORDER_DATA) { $env:AIRORDER_DATA = Join-Path $stateRoot 'airorder' }
if (-not $env:AIRORDER_FIBER_DIR) { $env:AIRORDER_FIBER_DIR = Join-Path $stateRoot 'devnet' }
$audioDeps = Join-Path $stateRoot 'audio-deps'
if (-not (Test-Path (Join-Path $audioDeps 'imageio_ffmpeg')) -or -not (Test-Path (Join-Path $audioDeps 'numpy'))) {
    python -m pip install --disable-pip-version-check --target $audioDeps -r (Join-Path $projectRoot 'requirements.txt')
    if ($LASTEXITCODE) { throw 'Audio dependency installation failed.' }
}
$env:PYTHONPATH = $audioDeps
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
if ($Restart) {
    python (Join-Path $projectRoot 'run.py') stop
    if ($LASTEXITCODE) { throw 'The previous supervisor did not release its workspace.' }
}
if (-not $AppOnly -and $env:AIRORDER_NETWORK -ne 'testnet') {
    $manager = Join-Path $projectRoot 'ops/devnet.py'
    if (-not (Test-Path (Join-Path $env:AIRORDER_FIBER_DIR 'cli/node_modules/@offckb/cli/build/index.js'))) {
        python $manager install
        if ($LASTEXITCODE) { throw 'OffCKB installation failed.' }
    }
    python $manager start
    if ($LASTEXITCODE) { throw 'OffCKB did not start. Use -AppOnly for the radio and evidence desks.' }
    python $manager channel
    if ($LASTEXITCODE) { throw 'Unable to verify the development channel.' }
}
python (Join-Path $projectRoot 'run.py') start
exit $LASTEXITCODE
