Unicode True
RequestExecutionLevel user
ManifestDPIAware true
!ifdef TEST_INSTALLER
  SetCompress off
!else
  SetCompressor /SOLID lzma
  SetCompressorDictSize 32
!endif
CRCCheck force
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "Sections.nsh"

!define PAYLOAD "..\build\release"
!define GEN "..\build\installer"
!define ICO "..\assets\XYZ.ico"
!ifdef TEST_INSTALLER
  !define ID "XYZ-SSH-SetupTest"
!else
  !define ID "XYZ-SSH"
!endif
!define REMOVE "Software\Microsoft\Windows\CurrentVersion\Uninstall\${ID}"
!define RUNTIME "Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
!define MARKER "XYZ-SSH.install.ini"
Name "${ID}"
Caption "${ID} ${VERSION} 安装向导"
UninstallCaption "卸载 ${ID}"
BrandingText "XYZ-SSH   ·   ${VERSION}   /   x64"
OutFile "${DEST}"
InstallDir "$LOCALAPPDATA\Programs\${ID}"
InstallDirRegKey HKCU "${REMOVE}" "InstallLocation"
VIProductVersion ${VERSION}.0
VIAddVersionKey /LANG=2052 "ProductName" "XYZ-SSH"
VIAddVersionKey /LANG=2052 "CompanyName" "XYZ"
VIAddVersionKey /LANG=2052 "FileDescription" "XYZ-SSH 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "XYZ-SSH"
ShowInstDetails nevershow
ShowUninstDetails nevershow
!define MUI_ICON "${ICO}"
!define MUI_UNICON "${ICO}"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP "${GEN}\header.bmp"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${GEN}\welcome.bmp"
!define MUI_UNWELCOMEFINISHPAGE_BITMAP "${GEN}\welcome.bmp"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 XYZ-SSH ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "在一个窗口中管理 SSH 会话、查看服务器信息并对照多台主机的分析结果。$\r$\n$\r$\n程序仅为当前用户安装，已包含 .NET 桌面运行时。缺少 WebView2 时，向导会提示联网安装。$\r$\n$\r$\n更新将保留连接、快捷指令和本地分析归档。"
!insertmacro MUI_PAGE_WELCOME
!define MUI_COMPONENTSPAGE_TEXT_TOP "选择是否在桌面上创建快捷方式。开始菜单始终保留启动入口。"
!define MUI_COMPONENTSPAGE_NODESC
!insertmacro MUI_PAGE_COMPONENTS
!define MUI_DIRECTORYPAGE_TEXT_TOP "选择可写的独立目录。分析结果将自动保存在该目录下的「分析数据」文件夹中。升级或修复时请沿用原安装位置。"
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckTarget
!define MUI_PAGE_CUSTOMFUNCTION_SHOW ShowTarget
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "XYZ-SSH 安装完成"
!define MUI_FINISHPAGE_TEXT "可以从开始菜单打开 XYZ-SSH，在首页新建或选择连接。$\r$\n$\r$\n分析结果保存在$\r$\n$INSTDIR\分析数据"
!define MUI_FINISHPAGE_RUN "$INSTDIR\XYZ-SSH.exe"
!define MUI_FINISHPAGE_RUN_TEXT "立即打开 XYZ-SSH"
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchApp
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "将移除 XYZ-SSH 程序文件和快捷方式。$\r$\n$\r$\n保存的连接、快捷指令、个人设置和「分析数据」将留在本机。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "SimpChinese"

Var previous
Var lockHandle

!macro StopSetup text code
  MessageBox MB_OK|MB_ICONEXCLAMATION "${text}" /SD IDOK
  SetErrorLevel ${code}
  Abort
!macroend
; Share the desktop host's named mutex. Never terminate a running session.
!macro LockApp
  SetShellVarContext current
  SetRegView 64
  System::Call 'advapi32::GetUserNameW(w .r0, *i ${NSIS_MAX_STRLEN}) i .r1'
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\XYZ-SSH-$0") p .r1 ?e'
  Pop $2
  StrCpy $lockHandle $1
  ${If} $1 == 0
  ${OrIf} $2 == 183
    !insertmacro StopSetup "请先保存工作并退出 XYZ-SSH 和其他安装窗口，再重试。" 11
  ${EndIf}
  ReadRegStr $previous HKCU "${REMOVE}" "InstallLocation"
!macroend

Function LaunchApp
  StrCpy $0 $lockHandle
  System::Call 'kernel32::CloseHandle(p r0)'
  SetOutPath "$INSTDIR"
  Exec '"$INSTDIR\XYZ-SSH.exe"'
FunctionEnd

Function ShowTarget
  ${If} $previous != ""
    EnableWindow $mui.DirectoryPage.Directory 0
    EnableWindow $mui.DirectoryPage.BrowseButton 0
  ${EndIf}
FunctionEnd

; Refuse redirected package directories on both installation and removal.
!macro GuardFolder path
  System::Call 'kernel32::GetFileAttributesW(w "${path}") i .r8'
  ${If} $8 != -1
    IntOp $8 $8 & 0x410
    ${If} $8 != 16
      !insertmacro StopSetup "目标包含目录链接或冲突文件，操作已停止。$\r$\n${path}" 13
    ${EndIf}
  ${EndIf}
!macroend
!macro CheckFolders
  !insertmacro GuardFolder "$INSTDIR"
  !insertmacro GuardFolder "$INSTDIR\分析数据"
  !include "${GEN}\check-folders.nsh"
!macroend

!macro CheckOwner
  ReadINIStr $3 "$INSTDIR\${MARKER}" "Install" "Product"
  ReadINIStr $4 "$INSTDIR\${MARKER}" "Install" "Directory"
  ${If} $previous != $INSTDIR
  ${OrIf} $3 != "${ID}"
  ${OrIf} $4 != $INSTDIR
    !insertmacro StopSetup "安装记录和程序目录不一致。请检查原安装路径。$\r$\n$previous" 14
  ${EndIf}
!macroend

Function CheckTarget
  ; NSIS GetFullPathName requires an existing path. The Win32 call also
  ; normalizes paths for new directories supplied by the wizard or /D.
  System::Call 'kernel32::GetFullPathNameW(w "$INSTDIR", i ${NSIS_MAX_STRLEN}, w .r7, p 0) i .r6'
  ${If} $6 < 4
  ${OrIf} $6 > 135
    !insertmacro StopSetup "请选择有效的本地安装路径。" 12
  ${EndIf}
  StrCpy $INSTDIR $7
  ${GetRoot} "$INSTDIR" $0
  ${GetFileName} "$INSTDIR" $1
  StrLen $2 $INSTDIR
  StrCpy $3 $INSTDIR 2
  ${If} $2 < 4
  ${OrIf} $2 > 135
  ${OrIf} $3 == "\\"
  ${OrIf} $INSTDIR == $0
  ${OrIf} $INSTDIR == "$0\"
  ${OrIf} $INSTDIR == $WINDIR
  ${OrIf} $INSTDIR == $SYSDIR
  ${OrIf} $1 == "FinalShell"
  ${OrIf} $1 == "FinalShell-RS"
  ${OrIf} $1 == "分析数据"
    !insertmacro StopSetup "请选择本地磁盘上的独立文件夹，路径长度不超过 135 个字符。" 12
  ${EndIf}
  !insertmacro CheckFolders
  ${If} $previous != ""
    !insertmacro CheckOwner
    Return
  ${EndIf}
  ; After removal only an existing archive may share the new installation.
  ClearErrors
  FindFirst $0 $1 "$INSTDIR\*"
  ${DoUntil} ${Errors}
    ${If} $1 != "."
    ${AndIf} $1 != ".."
    ${AndIf} $1 != "分析数据"
      FindClose $0
      !insertmacro StopSetup "此文件夹包含其他文件。请选择空文件夹或仅含「分析数据」的原安装目录。" 12
    ${EndIf}
    FindNext $0 $1
  ${Loop}
  FindClose $0
  ClearErrors
FunctionEnd

Function ReadWebView
  ReadRegStr $0 HKLM "Software\WOW6432Node\${RUNTIME}" "pv"
  ${If} $0 == ""
  ${OrIf} $0 == "0.0.0.0"
    ReadRegStr $0 HKCU "Software\${RUNTIME}" "pv"
  ${EndIf}
  ClearErrors
FunctionEnd

Function RequireWebView
  Call ReadWebView
  ${If} $0 == ""
  ${OrIf} $0 == "0.0.0.0"
    MessageBox MB_YESNO|MB_ICONQUESTION "界面需要 Microsoft Edge WebView2。现在通过微软安装程序联网安装该运行库吗？" /SD IDNO IDYES installRuntime
    SetErrorLevel 15
    Abort
    installRuntime:
    InitPluginsDir
    File /oname=$PLUGINSDIR\WebView2Setup.exe "${GEN}\MicrosoftEdgeWebview2Setup.exe"
    DetailPrint "正在安装 Microsoft Edge WebView2…"
    ExecWait '"$PLUGINSDIR\WebView2Setup.exe" /silent /install' $1
    Call ReadWebView
    ${If} $0 == ""
    ${OrIf} $0 == "0.0.0.0"
      !insertmacro StopSetup "WebView2 安装未完成。请检查网络，或先离线安装 Microsoft Edge WebView2 运行库。" 15
    ${EndIf}
  ${EndIf}
FunctionEnd


Section "XYZ-SSH 主程序与分析核心" Main
  SectionIn RO
  Call CheckTarget
  Call RequireWebView
  SetOutPath "$INSTDIR"
  ClearErrors
  FileOpen $0 "$INSTDIR\${MARKER}" w
  ${If} ${Errors}
    !insertmacro StopSetup "无法写入所选目录，请改用当前用户可写的文件夹。" 16
  ${EndIf}
  FileWriteWord $0 0xFEFF
  FileClose $0
  WriteINIStr "$INSTDIR\${MARKER}" "Install" "Product" "${ID}"
  WriteINIStr "$INSTDIR\${MARKER}" "Install" "Directory" "$INSTDIR"
  WriteINIStr "$INSTDIR\${MARKER}" "Install" "Version" "${VERSION}"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${REMOVE}" "InstallLocation" "$INSTDIR"
  ${If} ${Errors}
    !insertmacro StopSetup "未能写入安装记录，请检查文件夹权限。" 16
  ${EndIf}
  SetOverwrite on
  !include "${GEN}\extract.nsh"
  SetOutPath "$INSTDIR"
  CreateDirectory "$INSTDIR\分析数据"
  CreateDirectory "$SMPROGRAMS\${ID}"
  CreateShortCut "$SMPROGRAMS\${ID}\${ID}.lnk" "$INSTDIR\XYZ-SSH.exe"
  CreateShortCut "$SMPROGRAMS\${ID}\使用说明.lnk" "$WINDIR\System32\notepad.exe" '"$INSTDIR\XYZ-SSH 使用说明.md"'
  WriteRegStr HKCU "${REMOVE}" "DisplayName" "${ID}"
  WriteRegStr HKCU "${REMOVE}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${REMOVE}" "DisplayIcon" "$INSTDIR\XYZ-SSH.exe,0"
  WriteRegStr HKCU "${REMOVE}" "Publisher" "XYZ"
  WriteRegStr HKCU "${REMOVE}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${REMOVE}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${REMOVE}" "NoModify" 1
  WriteRegDWORD HKCU "${REMOVE}" "NoRepair" 1
  WriteRegDWORD HKCU "${REMOVE}" "EstimatedSize" ${KBYTES}
  ${If} ${Errors}
    !insertmacro StopSetup "安装尚未完成。请核对剩余磁盘空间和权限后重新运行安装包。" 16
  ${EndIf}
SectionEnd

Section "创建桌面快捷方式" DesktopShortcut
  CreateShortCut "$DESKTOP\${ID}.lnk" "$INSTDIR\XYZ-SSH.exe"
SectionEnd

Section -Finish
  ${IfNot} ${SectionIsSelected} ${DesktopShortcut}
  ${AndIf} $previous != ""
    Delete "$DESKTOP\${ID}.lnk"
  ${EndIf}
  SetErrorLevel 0
SectionEnd

Function .onInit
  ${IfNot} ${RunningX64}
    !insertmacro StopSetup "需要 64 位 Windows 系统。" 10
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    !insertmacro StopSetup "需要 Windows 10 或更新的系统。" 10
  ${EndIf}
  !insertmacro LockApp
  ${If} $previous != ""
  ${AndIfNot} ${FileExists} "$DESKTOP\${ID}.lnk"
    !insertmacro UnselectSection ${DesktopShortcut}
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro LockApp
  !insertmacro CheckFolders
  !insertmacro CheckOwner
FunctionEnd

Section "Uninstall"
  !insertmacro CheckOwner
  SetOutPath "$TEMP"
  ClearErrors
  !include "${GEN}\remove.nsh"
  IfFileExists "$INSTDIR\XYZ-SSH.exe" blocked
  IfFileExists "$INSTDIR\XYZ-Core\XYZ-Core.exe" blocked
  Delete "$DESKTOP\${ID}.lnk"
  Delete "$SMPROGRAMS\${ID}\${ID}.lnk"
  Delete "$SMPROGRAMS\${ID}\使用说明.lnk"
  RMDir "$SMPROGRAMS\${ID}"
  DeleteRegKey HKCU "${REMOVE}"
  Delete "$INSTDIR\${MARKER}"
  Delete "$INSTDIR\Uninstall.exe"
  ; Non-recursive RMDir only removes empty folders.
  RMDir "$INSTDIR\分析数据"
  RMDir "$INSTDIR"
  SetErrorLevel 0
  Goto done
  blocked:
  !insertmacro StopSetup "程序文件仍被占用。请退出 XYZ-SSH 后重试。" 17
  done:
SectionEnd

