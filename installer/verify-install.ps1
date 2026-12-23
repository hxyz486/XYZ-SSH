#requires -Version 7
param([Parameter(Mandatory)][string]$Folder, [switch]$TestInstaller)
$ErrorActionPreference='Stop'
$root=Split-Path -Path $PSScriptRoot -Parent
$id=if($TestInstaller){'XYZ-SSH-SetupTest'}else{'XYZ-SSH'}
$version=(Get-Content -LiteralPath "$root\package.json" -Raw | ConvertFrom-Json).version
$folder=(Resolve-Path -LiteralPath $Folder).Path
$reg=Get-ItemProperty -LiteralPath "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$id"
if($reg.DisplayName -ne $id -or $reg.DisplayIcon -ne "$folder\XYZ-SSH.exe,0" -or $reg.Publisher -ne 'XYZ'){throw 'Product registration mismatch'}
$info=(Get-Item -LiteralPath "$folder\XYZ-SSH.exe").VersionInfo
if($info.ProductName -ne 'XYZ-SSH' -or $info.ProductVersion -ne $version){throw 'Unexpected executable name or version'}
if($reg.InstallLocation -ne $folder -or $reg.DisplayVersion -ne $version -or $reg.UninstallString -ne ('"'+$folder+'\Uninstall.exe"')){throw 'Registration mismatch'}
if(!(Test-Path -LiteralPath "$folder\Uninstall.exe") -or !(Test-Path -LiteralPath "$folder\分析数据" -PathType Container)){throw 'Missing installation files'}
$ws=New-Object -ComObject WScript.Shell
$help="$([Environment]::GetFolderPath('Programs'))\$id\使用说明.lnk"
if(!(Test-Path -LiteralPath $help) -or $ws.CreateShortcut($help).Arguments.Trim('"') -ne "$folder\XYZ-SSH 使用说明.md"){throw 'Incorrect manual shortcut'}
foreach($path in @("$([Environment]::GetFolderPath('Desktop'))\$id.lnk","$([Environment]::GetFolderPath('Programs'))\$id\$id.lnk")){
    if(!(Test-Path -LiteralPath $path) -or $ws.CreateShortcut($path).TargetPath -ne "$folder\XYZ-SSH.exe"){throw "Incorrect shortcut $path"}
}
$manifest=Get-Content -LiteralPath "$root\build\installer\payload.sha256" -Encoding utf8
foreach($row in $manifest){
    $hash,$relative=$row -split '  ',2
    if($hash -ne (Get-FileHash -LiteralPath "$folder\$relative" -Algorithm SHA256).Hash){throw "Mismatch: $relative"}
}
Write-Host "PASS $id $version registration, desktop, start menu and $($manifest.Count) SHA-256 hashes"
