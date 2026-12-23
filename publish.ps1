#requires -Version 7
param([switch]$FrontendOnly,[switch]$NativeTest)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONUTF8='1'
New-Item -ItemType Directory -Force -Path 'analysis\work\deps' | Out-Null
$env:PYTHONPATH=(Resolve-Path -LiteralPath 'analysis\work\deps').Path
$target=if($NativeTest){'native-test'}else{'release'}
$out=Join-Path $PSScriptRoot "build\$target"
$define=if($NativeTest){'NATIVE_TEST'}else{'RELEASE'}
python -B installer\icons.py
if($LASTEXITCODE -ne 0){throw 'Icon build failed'}
node assemble.cjs
if($LASTEXITCODE -ne 0){throw 'UI build failed'}
# PyInstaller's executable cache tracks the icon path, not its contents.
$iconHash=(Get-FileHash -LiteralPath 'assets\XYZ.ico' -Algorithm SHA256).Hash
$iconStamp=Join-Path $PSScriptRoot 'build\core\icon.sha256'
$iconChanged=!(Test-Path -LiteralPath $iconStamp) -or (Get-Content -LiteralPath $iconStamp -Raw).Trim() -ne $iconHash
if(-not $FrontendOnly -or $iconChanged -or -not (Test-Path -LiteralPath 'build\core\XYZ-Core\XYZ-Core.exe')){
   $exeCache=Join-Path $PSScriptRoot 'analysis\work\freeze\XYZ-Core\EXE-00.toc'
   if($iconChanged -and (Test-Path -LiteralPath $exeCache -PathType Leaf)){Remove-Item -LiteralPath $exeCache}
   python -m PyInstaller -y --onedir --console --log-level WARN --name XYZ-Core --icon "$PSScriptRoot\assets\XYZ.ico" --distpath build\core --workpath analysis\work\freeze --specpath analysis\work --paths analysis --paths analysis\site --paths analysis\work\deps --copy-metadata PyMySQL --copy-metadata pg8000 --copy-metadata scramp --collect-all winpty --collect-data tzdata --hidden-import nacl._sodium --exclude-module sources --exclude-module dissect --exclude-module IPython --exclude-module notebook --exclude-module numpy --exclude-module pandas --exclude-module pyarrow --exclude-module tkinter --exclude-module PyQt6 --exclude-module PySide6 --exclude-module matplotlib --exclude-module scipy --exclude-module pytest --exclude-module pkg_resources --exclude-module setuptools analysis\bridge.py
   if($LASTEXITCODE -ne 0){throw 'Core package failed'}
   Set-Content -LiteralPath $iconStamp -Value $iconHash -Encoding ascii
}
# Only replace previously enumerated build products. Keep user files and archives out of the build.
$catalog=Join-Path $PSScriptRoot "build\$target.files"
if(Test-Path -LiteralPath $out){
   if((Get-Item -LiteralPath $out -Force).LinkType -or (Get-ChildItem -LiteralPath $out -Recurse -Force -Attributes ReparsePoint)){
      throw "Unexpected link in $out"
   }
   $old=if(Test-Path -LiteralPath $catalog){Get-Content -LiteralPath $catalog}
   $files=Get-ChildItem -LiteralPath $out -File -Recurse -Force
   foreach($f in $files){
      $relative=$f.FullName.Substring($out.Length+1)
      if($relative -notin $old -or $relative -like '分析数据\*'){throw "Unknown file in build folder: $relative"}
   }
   foreach($f in $files){Remove-Item -LiteralPath $f.FullName -Force}
}
dotnet publish analysis\host\Xyz.csproj -c Release -o $out -r win-x64 "-p:DefineConstants=$define" -p:RestoreIgnoreFailedSources=true -p:UseAppHost=true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true --self-contained true
if($LASTEXITCODE -ne 0){throw 'Host build failed'}
Copy-Item -LiteralPath 'build\core\XYZ-Core' -Destination $out -Recurse -Force
Copy-Item -LiteralPath 'XYZ-SSH 使用说明.md' -Destination $out -Force
foreach($name in @('Microsoft.Web.WebView2.Core.xml','Microsoft.Web.WebView2.WinForms.xml')){
   $doc=Join-Path $out $name
   if(Test-Path -LiteralPath $doc -PathType Leaf){Remove-Item -LiteralPath $doc}
}
$licenses=New-Item -ItemType Directory -Path "$out\licenses" -Force
Copy-Item -LiteralPath 'LICENSE' -Destination "$licenses\XYZ-SSH-AGPL-3.0-only.txt" -Force
python -B installer\notices.py $licenses.FullName
if($LASTEXITCODE -ne 0){throw 'Missing Python dependency notices'}
Copy-Item -LiteralPath 'build\xterm-LICENSE.txt' -Destination $licenses.FullName
$info=Get-Content -Raw -LiteralPath 'analysis\host\obj\project.assets.json' | ConvertFrom-Json
$nuget=$info.packageFolders.psobject.Properties.Name | Select-Object -First 1
$webver=([xml](Get-Content 'analysis\host\Xyz.csproj' -Raw)).Project.ItemGroup.PackageReference.Version
$runtime=Get-Content 'analysis\host\bin\Release\net8.0-windows\win-x64\XYZ-SSH.runtimeconfig.json' -Raw | ConvertFrom-Json
$netver=($runtime.runtimeOptions.includedFrameworks | Where-Object name -eq 'Microsoft.NETCore.App').version
foreach($item in @('LICENSE.txt','NOTICE.txt')){
   Copy-Item -LiteralPath "$nuget\microsoft.web.webview2\$webver\$item" -Destination "$licenses\WebView2-$item" -Force
}
foreach($item in @('LICENSE.TXT','THIRD-PARTY-NOTICES.TXT')){
   Copy-Item -LiteralPath "$nuget\microsoft.netcore.app.runtime.win-x64\$netver\$item" -Destination "$licenses\dotnet-$item" -Force
}
$pyBase=python -c "import sys; print(sys.base_prefix)"
Copy-Item -LiteralPath "$pyBase\LICENSE.txt" -Destination "$licenses\python-LICENSE.txt" -Force
$regexLicense=python -c "from importlib.metadata import distribution; d=distribution('regex'); print(next(d.locate_file(p) for p in d.files if str(p).endswith('/licenses/LICENSE.txt')))"
Copy-Item -LiteralPath $regexLicense -Destination "$licenses\regex-LICENSE.txt" -Force
if(-not (Get-ChildItem "$out\XYZ-Core" -Recurse -File -Filter '_regex*.pyd')){throw 'Missing regex extension'}
Get-ChildItem -LiteralPath $out -File -Recurse -Force | ForEach-Object { $_.FullName.Substring($out.Length+1) } | Sort-Object | Set-Content -LiteralPath $catalog -Encoding utf8
Get-ChildItem -LiteralPath $out | Format-Table Name,Length
