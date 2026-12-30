Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor zlib
SetDatablockOptimize off
CRCCheck force
SetOverwrite off
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "version.nsh"

!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\EasyTierOrbitLite"
!define RUNKEY "Software\Microsoft\Windows\CurrentVersion\Run"
!define EDGEKEY "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
!define APP "easytier-orbit.exe"
!define BASE "$LOCALAPPDATA\Programs\EasyTier Orbit"

Name "EasyTier Orbit"
OutFile "Lite.exe"
InstallDir "$LOCALAPPDATA\Programs\EasyTier Orbit"
BrandingText "EasyTier Orbit  ·  ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "EasyTier Orbit"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "EasyTier Orbit"
VIAddVersionKey "FileDescription" "EasyTier Orbit ${VERSION} x64 轻量安装程序"

!define MUI_ICON "orbit.ico"
!define MUI_UNICON "orbit.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 EasyTier Orbit"
!define MUI_WELCOMEPAGE_TEXT "Windows x64  ·  轻量版  ·  ${VERSION}$\r$\n$\r$\n安装到当前用户的本地程序目录并创建开始菜单快捷方式。首次打开后可下载或导入 EasyTier 内核。$\r$\n$\r$\n需要 WebView2 和 Visual C++ x64 运行库。此版本不安装后台服务。$\r$\n$\r$\n请先从托盘退出旧客户端。启动时可能恢复此前记住的连接。"
!define MUI_FINISHPAGE_TITLE "安装完成"
!define MUI_FINISHPAGE_TEXT "在开始菜单搜索 EasyTier Orbit 即可启动。$\r$\n$\r$\n若系统缺少运行库，请先完成微软运行库安装。首次使用可按提示导入原版 EasyTier 2.7.2，或直接进入管理控制台。"
!define MUI_UNCONFIRMPAGE_TEXT_TOP "请先从托盘退出 EasyTier Orbit。卸载将移除轻量版和开始菜单快捷方式，保留用户配置、设备身份、自行导入的内核和其他文件。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "SimpChinese"

Var SetupMutex
!macro Stop code message
  SetErrorLevel ${code}
  IfSilent +2
    MessageBox MB_ICONSTOP|MB_OK "${message}  (${code})"
  Abort
!macroend

!macro Init
  ${IfNot} ${IsNativeAMD64}
    !insertmacro Stop 60 "需要 Windows x64"
  ${EndIf}
  SetShellVarContext current
  SetRegView 64
  StrCpy $INSTDIR "${BASE}"
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Local\EasyTierOrbitLiteInstaller")p.r1 ?e'
  Pop $2
  StrCpy $SetupMutex $1
  ${If} $1 = 0
  ${OrIf} $2 = 183
    !insertmacro Stop 61 "请先完成另一个安装或卸载操作"
  ${EndIf}
!macroend

; Never walk a link or junction while installing or deleting the known payload.
!macro PlainDirectory path
  StrCpy $1 "${path}"
  System::Call 'kernel32::GetFileAttributesW(w r1)i.r2'
  IntOp $2 $2 & 0x410
  ${If} $2 <> 16
    !insertmacro Stop 62 "安装目录不可访问或包含目录链接"
  ${EndIf}
!macroend

Function .onInit
  !insertmacro Init
FunctionEnd
Function un.onInit
  !insertmacro Init
FunctionEnd

!macro RemoveOwnedFiles
  !include "remove.nsh"
  RMDir "$INSTDIR\notices"
  RMDir "$INSTDIR\bundled-core"
!macroend

; Only an interactive install may offer links. Never launch a downloaded binary.
Function OfferRuntimes
  IfSilent done
  SetRegView 32
  ReadRegStr $0 HKLM "${EDGEKEY}" "pv"
  ${If} $0 == ""
  ${OrIf} $0 == "0.0.0.0"
    ReadRegStr $0 HKCU "${EDGEKEY}" "pv"
  ${EndIf}
  SetRegView 64
  ${If} $0 == ""
  ${OrIf} $0 == "0.0.0.0"
    MessageBox MB_YESNO|MB_ICONQUESTION "未检测到 WebView2 运行库。打开微软官方下载页？请选择 Evergreen 运行库并完成安装。" IDNO +2
    ExecShell "open" "https://developer.microsoft.com/microsoft-edge/webview2/#download"
  ${EndIf}
  IfFileExists "$WINDIR\Sysnative\vcruntime140.dll" 0 missing
  IfFileExists "$WINDIR\Sysnative\vcruntime140_1.dll" done
  missing:
    MessageBox MB_YESNO|MB_ICONQUESTION "未检测到完整的 Visual C++ x64 运行库。通过浏览器下载微软安装程序？下载后请自行运行。" IDNO done
    ExecShell "open" "https://aka.ms/vc14/vc_redist.x64.exe"
  done:
FunctionEnd

Section "EasyTier Orbit"
  ; The /D switch must not redirect a fixed, per-user installation.
  StrCpy $INSTDIR "${BASE}"
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  ${If} $0 != ""
    !insertmacro Stop 63 "轻量版已安装。如需重新安装，请先从系统应用列表卸载"
  ${EndIf}
  IfFileExists "$SMPROGRAMS\EasyTier Orbit.lnk" occupied
  !insertmacro PlainDirectory "$LOCALAPPDATA"
  CreateDirectory "$LOCALAPPDATA\Programs"
  !insertmacro PlainDirectory "$LOCALAPPDATA\Programs"
  StrCpy $1 $INSTDIR
  System::Call 'kernel32::CreateDirectoryW(w r1,p 0)i.r0'
  ${If} $0 == 0
    ; Permit reinstall after uninstall preserved a user-imported core.
    !insertmacro PlainDirectory "$INSTDIR"
    ClearErrors
    FindFirst $3 $4 "$INSTDIR\*"
    IfErrors occupied
    scan:
      StrCmp $4 "" accepted
      StrCmp $4 "." next
      StrCmp $4 ".." next
      StrCmp $4 "core" next
      FindClose $3
      Goto occupied
    next:
      FindNext $3 $4
      Goto scan
    accepted:
      FindClose $3
      IfFileExists "$INSTDIR\core" 0 fresh
      !insertmacro PlainDirectory "$INSTDIR\core"
  ${EndIf}
  fresh:
  !insertmacro PlainDirectory "$INSTDIR"
  ClearErrors
  !include "files.nsh"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors failed
  SetOutPath "$INSTDIR"
  ClearErrors
  CreateShortcut "$SMPROGRAMS\EasyTier Orbit.lnk" "$INSTDIR\${APP}"
  IfErrors failed
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "DisplayName" "EasyTier Orbit (Lite)"
  WriteRegStr HKCU "${KEY}" "InstallVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${APP}"
  WriteRegStr HKCU "${KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '$\"$INSTDIR\Uninstall.exe$\" /S'
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${KIB}
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  IfErrors rollback
  Call OfferRuntimes
  SetErrorLevel 0
  Goto done
  occupied:
    !insertmacro Stop 63 "已有同名快捷方式或安装目录，请先检查并备份其中的文件"
  rollback:
    DeleteRegKey HKCU "${KEY}"
    Delete "$SMPROGRAMS\EasyTier Orbit.lnk"
  failed:
    SetOutPath "$TEMP"
    Delete "$INSTDIR\${APP}"
    !insertmacro RemoveOwnedFiles
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
    !insertmacro Stop 64 "写入文件或注册安装信息失败，请检查目录和磁盘空间"
  done:
SectionEnd

Section "Uninstall"
  StrCpy $INSTDIR "${BASE}"
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  ReadRegStr $1 HKCU "${KEY}" "InstallVersion"
  ${If} $0 != $INSTDIR
  ${OrIf} $1 != "${VERSION}"
    !insertmacro Stop 65 "安装记录与本版本不一致，已停止卸载"
  ${EndIf}
  !insertmacro PlainDirectory "$LOCALAPPDATA"
  !insertmacro PlainDirectory "$LOCALAPPDATA\Programs"
  !insertmacro PlainDirectory "$INSTDIR"
  !insertmacro PlainDirectory "$INSTDIR\notices"
  !insertmacro PlainDirectory "$INSTDIR\bundled-core"
  SetOutPath "$TEMP"
  ClearErrors
  Delete "$INSTDIR\${APP}"
  IfErrors running
  !insertmacro RemoveOwnedFiles
  ReadRegStr $0 HKCU "${RUNKEY}" "EasyTierOrbit"
  ${If} $0 == '$\"$INSTDIR\${APP}$\" --orbit-autostart'
    DeleteRegValue HKCU "${RUNKEY}" "EasyTierOrbit"
  ${EndIf}
  Delete "$SMPROGRAMS\EasyTier Orbit.lnk"
  DeleteRegKey HKCU "${KEY}"
  Delete "$INSTDIR\Uninstall.exe"
  ; A nonempty directory belongs to the user. Never use recursive deletion here.
  RMDir "$INSTDIR"
  SetErrorLevel 0
  Goto done
  running:
    !insertmacro Stop 67 "请从托盘退出客户端后重试"
  done:
SectionEnd
