param(
    [string]$DistDir = "dist\iPhone_SSH_Manager",
    [string]$OutputDir = "release"
)

$ErrorActionPreference = "Stop"
$dist = (Resolve-Path $DistDir).Path
$output = Join-Path (Get-Location) $OutputDir
$stage = Join-Path $output "iPhone_SSH_Manager"
$zip = Join-Path $output "iPhone_SSH_Manager-windows.zip"
$checksum = "$zip.sha256"

if (Test-Path -LiteralPath $output) {
    Remove-Item -LiteralPath $output -Recurse -Force
}
New-Item -ItemType Directory -Path $stage -Force | Out-Null

Get-ChildItem -LiteralPath $dist -Force | ForEach-Object {
    if ($_.Name -notin @("data", "logs")) {
        Copy-Item -LiteralPath $_.FullName `
            -Destination (Join-Path $stage $_.Name) -Recurse -Force
    }
}

if (Test-Path -LiteralPath "update_config.json") {
    Copy-Item -LiteralPath "update_config.json" `
        -Destination (Join-Path $stage "update_config.json") -Force
}

Compress-Archive -Path $stage -DestinationPath $zip `
    -CompressionLevel Optimal
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLower()
"$hash  iPhone_SSH_Manager-windows.zip" |
    Set-Content -LiteralPath $checksum -Encoding ascii

Write-Output "Release package: $zip"
Write-Output "SHA-256: $hash"
