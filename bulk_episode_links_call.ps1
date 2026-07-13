$ErrorActionPreference = "Stop"
$api = "https://test.universalmoviezone.xyz/index.php/api128/save_episode_links_bulk"
$jsonPath = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "bulk_episode_links_example.json"

Invoke-RestMethod `
  -Uri $api `
  -Method Post `
  -ContentType "application/json" `
  -Body (Get-Content -LiteralPath $jsonPath -Raw)
