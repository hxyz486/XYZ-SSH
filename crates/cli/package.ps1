#requires -Version 7.0
# Build only the CLI. Package an explicit allowlist, never the contents of a workspace.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$target = Join-Path $PSScriptRoot 'target'
$manifest = Join-Path $PSScriptRoot 'Cargo.toml'
cargo build --manifest-path $manifest --target-dir $target --release --locked
if ($LASTEXITCODE) { throw 'CLI build failed' }

$exe = Join-Path $target 'release/XYZ-SSH-CLI.exe'
$description = & $exe schema | ConvertFrom-Json -Depth 32
if ($LASTEXITCODE -or $description.status -ne 'ok' -or $description.schema_version -ne 1) {
    throw 'Invalid CLI schema'
}
$version = $description.version
if ($version -ne (Get-Item -LiteralPath $exe).VersionInfo.ProductVersion) {
    throw 'CLI version resource does not match the binary'
}

$out = Join-Path $root "dist/cli-v$version"
[IO.Directory]::CreateDirectory($out) | Out-Null
Copy-Item -LiteralPath $exe -Destination $out -Force
foreach ($name in 'CLI.md', 'LICENSE', 'THIRD_PARTY.txt') {
    Copy-Item -LiteralPath (Join-Path $root $name) -Destination $out -Force
}
$schema = Join-Path $out 'request.schema.json'
$description.input_schema | ConvertTo-Json -Depth 32 | Set-Content -LiteralPath $schema -Encoding utf8NoBOM
$files = @('XYZ-SSH-CLI.exe', 'CLI.md', 'LICENSE', 'THIRD_PARTY.txt', 'request.schema.json') |
    ForEach-Object { Join-Path $out $_ }
$zip = Join-Path $out "XYZ-SSH-CLI-$version-x64.zip"
Compress-Archive -LiteralPath $files -DestinationPath $zip -CompressionLevel Optimal -Force
$hashes = foreach ($file in ($files + $zip)) {
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $([IO.Path]::GetFileName($file))"
}
$hashes | Set-Content -LiteralPath (Join-Path $out 'SHA256SUMS.txt') -Encoding ascii
Write-Output $zip
