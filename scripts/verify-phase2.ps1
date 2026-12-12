param()
$ErrorActionPreference='Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$settings=@{}
$settings=@{MUSICSTUDIO_API_PORT="18001";MUSICSTUDIO_API_TOKEN="e2e-only-no-live-provider-keys"}
$port=if($settings.MUSICSTUDIO_API_PORT){$settings.MUSICSTUDIO_API_PORT}else{'8000'}
$base="http://localhost:$port/api/v1"
$headers=@{Authorization='Bearer '+$settings.MUSICSTUDIO_API_TOKEN}
$projects=Invoke-RestMethod -Uri "$base/productions?limit=24" -Headers $headers
$project=$projects.items | Where-Object {$_.title -like 'festival_concert *'} | Select-Object -First 1
if(-not $project){throw 'No labeled Phase 2 acceptance production exists. Run browser acceptance first.'}
$looksBefore=Invoke-RestMethod -Uri "$base/productions/$($project.id)/looks" -Headers $headers
$identities=Invoke-RestMethod -Uri "$base/performers/$($project.performer_id)/identities" -Headers $headers
$identity=$identities | Where-Object {$_.id -eq $project.identity_version_id}
if($identity.status -ne 'approved'){throw 'Expected locked approved identity'}
$identitySnapshot=$identity | ConvertTo-Json -Depth 30 -Compress
$lookSnapshot=$looksBefore | ConvertTo-Json -Depth 30 -Compress
docker compose restart postgres api
if($LASTEXITCODE -ne 0){throw 'Restart failed'}
$ready=$false
for($attempt=0;$attempt -lt 60;$attempt++){
 try{Invoke-RestMethod "$base/health/ready" | Out-Null;$ready=$true;break}catch{Start-Sleep -Seconds 2}
}
if(-not $ready){throw 'API did not become ready'}
$lookAfter=Invoke-RestMethod -Uri "$base/productions/$($project.id)/looks" -Headers $headers
$identityAfter=Invoke-RestMethod -Uri "$base/performers/$($project.performer_id)/identities" -Headers $headers
$identityAfter=$identityAfter | Where-Object {$_.id -eq $project.identity_version_id}
if(($identityAfter | ConvertTo-Json -Depth 30 -Compress) -ne $identitySnapshot){throw 'Identity snapshot changed across restart'}
if(($lookAfter | ConvertTo-Json -Depth 30 -Compress) -ne $lookSnapshot){throw 'Look versions changed across restart'}
foreach($reference in $identityAfter.references){
 $preview=Invoke-WebRequest -Uri "$base/references/$($reference.id)/preview" -Headers $headers
 if($preview.StatusCode -ne 200){throw 'Reference preview missing after restart'}
}
@{status='passed';production_id=$project.id;identity_version_id=$project.identity_version_id;members=$identityAfter.members.Count;look_versions=$lookAfter.Count;reference_previews=$identityAfter.references.Count} | ConvertTo-Json


