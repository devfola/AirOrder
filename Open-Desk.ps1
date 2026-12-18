param([ValidateSet('advertiser','station','reviewer')][string]$Role='advertiser')
$ErrorActionPreference = 'Stop'
$privateRoot = $env:AIRORDER_DATA
if (-not $privateRoot) {
    $privateRoot = Join-Path $PSScriptRoot '.runtime/airorder'
}
$links = Get-Content -Raw -LiteralPath (Join-Path $privateRoot 'private/desk-links.json') | ConvertFrom-Json
Start-Process $links.$Role
