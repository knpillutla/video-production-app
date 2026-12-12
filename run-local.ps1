param([switch]$SkipBuild)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Install Docker Desktop and enable Linux containers.' }
docker info | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop with Linux containers, then retry.' }
if (-not (Test-Path -LiteralPath '.env')) {
    $dbSecret = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLowerInvariant()
    $apiSecret = [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
    @("POSTGRES_PASSWORD=$dbSecret", "MUSICSTUDIO_API_TOKEN=$apiSecret", 'MUSICSTUDIO_MEDIA_PATH=./media', 'MUSICSTUDIO_STORAGE_BACKEND=local', "MUSICSTUDIO_SESSION_SECRET=$apiSecret") | Set-Content -LiteralPath '.env'
    Write-Host 'Created .env with unique local credentials. Use MUSICSTUDIO_API_TOKEN to unlock the UI.'
}
$apiPort = 8000
$webPort = 3000
foreach ($line in Get-Content .env) {
    if ($line -match '^MUSICSTUDIO_API_PORT=(\d+)$') { $apiPort = [int]$Matches[1] }
    if ($line -match '^MUSICSTUDIO_WEB_PORT=(\d+)$') { $webPort = [int]$Matches[1] }
}
if (-not (Test-Path -LiteralPath providers.local.json)) { Copy-Item providers.example.json providers.local.json }
New-Item -ItemType Directory -Force media | Out-Null
docker compose config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Invalid Compose environment. Review .env.' }
$composeArgs = @('compose', 'up', '-d', '--wait', '--wait-timeout', '240')
if (-not $SkipBuild) { $composeArgs += '--build' }
& docker @composeArgs
if ($LASTEXITCODE -ne 0) { throw "Startup failed. Check configured ports $webPort/$apiPort and run docker compose logs." }
Invoke-RestMethod "http://localhost:$apiPort/api/v1/health/ready" | ConvertTo-Json
Invoke-WebRequest "http://localhost:$webPort/healthz" | Out-Null
Write-Host "Studio: http://localhost:$webPort | API: http://localhost:$apiPort/docs"



