param()
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
docker compose --profile test up -d api-e2e worker-e2e scheduler-e2e web-e2e
if ($LASTEXITCODE -ne 0) { throw 'Isolated test environment failed to start' }
docker compose --profile test run --rm --volume "${PWD}/web/e2e:/app/e2e:ro" e2e node e2e/run.mjs
if ($LASTEXITCODE -ne 0) { throw 'Browser acceptance tests failed' }
Write-Output 'Acceptance tests passed against the isolated E2E database and media volume.'
