#requires -Version 7
param([switch]$SkipPublish,[switch]$TestInstaller,[string]$MakeNSIS)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
if(!$SkipPublish){ & "$PSScriptRoot\publish.ps1" }
if(!$MakeNSIS){
    $cmd=Get-Command 'makensis.exe' -ErrorAction SilentlyContinue
    $MakeNSIS=if($cmd){$cmd.Source}else{"$env:LOCALAPPDATA\electron-builder\Cache\nsis\nsis-3.0.4.1\Bin\makensis.exe"}
}
if(!(Test-Path -LiteralPath $MakeNSIS -PathType Leaf)){throw 'Use -MakeNSIS to specify makensis.exe'}
$version=(Get-Content -LiteralPath package.json -Raw | ConvertFrom-Json).version
$release=(Resolve-Path -LiteralPath 'build\release').Path
if((Get-Item -LiteralPath $release).LinkType -or (Get-ChildItem -LiteralPath $release -Recurse -Force -Attributes ReparsePoint)){throw 'Links are not allowed in the payload'}
if((Get-Item -LiteralPath "$release\XYZ-SSH.exe").VersionInfo.ProductVersion -ne $version){throw 'Host version mismatch'}
python -B -X utf8 installer/prepare.py
if($LASTEXITCODE){throw 'Release validation failed'}
$loader=Join-Path $PSScriptRoot 'build\installer\MicrosoftEdgeWebview2Setup.exe'
if(!(Test-Path -LiteralPath $loader)){
    Invoke-WebRequest -Uri 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $loader
}
$signature=Get-AuthenticodeSignature -FilePath $loader
if($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '^CN=Microsoft Corporation,' -or
   (Get-Item -LiteralPath $loader).VersionInfo.OriginalFilename -ne 'MicrosoftEdgeUpdateSetup.exe'){
    throw 'Microsoft WebView2 installer signature or product name is invalid'
}
$size=[int][Math]::Ceiling((Get-ChildItem -LiteralPath $release -Recurse -File | Measure-Object -Property Length -Sum).Sum/1KB)
$dest=Join-Path $PSScriptRoot "dist\XYZ-SSH-Setup-$version-x64.exe"
$flags=@('/V2','/INPUTCHARSET','UTF8',"/DVERSION=$version","/DKBYTES=$size")
if($TestInstaller){
   $flags+='/DTEST_INSTALLER'
   $dest=Join-Path $PSScriptRoot 'build\installer\test-setup.exe'
}else{
   New-Item -ItemType Directory -Force -Path "$PSScriptRoot\dist" | Out-Null
}
& $MakeNSIS @flags "/DDEST=$dest" 'installer\XYZ-SSH.nsi'
if($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $dest)){throw 'Setup build failed'}
$sha=(Get-FileHash -LiteralPath $dest -Algorithm SHA256).Hash
"$sha  $([IO.Path]::GetFileName($dest))" | Set-Content -LiteralPath "$dest.sha256" -Encoding ascii
Write-Host "$dest  $sha"
