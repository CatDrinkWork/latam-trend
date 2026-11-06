$ErrorActionPreference = "Stop"
$dist = "E:\Q_project\GitHubProject\latam-trend\packaging\dist"
$app = Join-Path $dist "LatamTrendAssistant"

# Clean up previous staging/test dirs
Get-ChildItem -Path $dist -Directory -Force | Where-Object { $_.Name -like "_stage_*" -or $_.Name -eq "_rbtest" } | ForEach-Object { Remove-Item $_.FullName -Recurse -Force }

$stamp = Get-Date -Format "yyyyMMddHHmmss"
# Stage under a temp root but keep the app folder's clean name "LatamTrendAssistant",
# so the zip extracts to LatamTrendAssistant/ (not _stage_<timestamp>/).
$stageRoot = Join-Path $dist ("_stage_" + $stamp)
$stageApp = Join-Path $stageRoot "LatamTrendAssistant"
New-Item -ItemType Directory -Path $stageApp -Force | Out-Null

# Copy everything at exe level except test 'data' output and any debug log
Get-ChildItem -Path $app -Force | Where-Object { $_.Name -ne "data" -and $_.Name -ne "_cairo_debug.log" } | ForEach-Object {
    Copy-Item -Path $_.FullName -Destination $stageApp -Recurse -Force
}

$zip = Join-Path $dist "LatamTrendAssistant_dist.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path $stageApp -DestinationPath $zip -CompressionLevel Optimal
Remove-Item $stageRoot -Recurse -Force

$size = (Get-Item $zip).Length / 1MB
Write-Output ("ZIP OK -> {0}  ({1:N1} MB)" -f $zip, $size)

Add-Type -AssemblyName System.IO.Compression.FileSystem
$z = [System.IO.Compression.ZipFile]::OpenRead($zip)
$hasData = $z.Entries | Where-Object { $_.FullName -match '[/\\]data[/\\]' } | Select-Object -First 1
if ($hasData) { Write-Output "WARN: data present" } else { Write-Output "CONFIRM: no data folder in zip" }
$top = $z.Entries | ForEach-Object { ($_.FullName -split '\\|/')[1] } | Sort-Object -Unique
Write-Output ("Top entries under root folder: " + ($top -join ', '))
$z.Dispose()
