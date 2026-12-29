Unicode true
ManifestDPIAware true
RequestExecutionLevel admin
SetCompressor zlib
SetDatablockOptimize off
CRCCheck force
SetOverwrite off
!include "MUI2.nsh"
!include "x64.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "sizes.nsh"

Name "EasyTier Orbit"
OutFile "OrbitOffline.exe"
BrandingText "EasyTier Orbit  ·  0.8.0"
InstallDir "$PROGRAMFILES64\EasyTier Orbit"
VIProductVersion "0.8.0.0"
VIAddVersionKey "ProductName" "EasyTier Orbit"
VIAddVersionKey "ProductVersion" "0.8.0"
VIAddVersionKey "FileDescription" "EasyTier Orbit 0.8.0 x64 离线安装程序"
VIAddVersionKey "FileVersion" "0.8.0"
VIAddVersionKey "LegalCopyright" "EasyTier Orbit"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\EasyTierOrbit"
!define MUI_ICON "orbit.ico"
!define MUI_UNICON "orbit.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装或升级 EasyTier Orbit"
!ifdef LITE
  !define RUNTIME_NOTE "轻量版需要已安装的系统级 Microsoft Edge WebView2 运行库。"
!else
  !define RUNTIME_NOTE "完整版包含应用专用的 WebView2 运行库。"
!endif
!define MUI_WELCOMEPAGE_TEXT "Windows x64  ·  本地测试版$\r$\n$\r$\n${RUNTIME_NOTE} 安装过程不需要联网。$\r$\n$\r$\n从 0.7.3 升级前请退出桌面客户端。升级会保留配置，并短暂中断正在运行的服务和房间连接。请先结束游戏。"
!define MUI_FINISHPAGE_TITLE "安装完成"
!define MUI_FINISHPAGE_TEXT "在开始菜单搜索 EasyTier Orbit 即可启动。$\r$\n$\r$\n首次安装默认不开启服务。升级会保留原有服务状态，房间重新连接可能需要一些时间。"
!define MUI_UNCONFIRMPAGE_TEXT_TOP "请先从设置或托盘退出客户端。卸载会停止本程序的服务及相关网络连接，保留个人设置和设备身份。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "SimpChinese"

Var GuardStatus
Var SetupMutex
Var Upgrade
!macro Stop message
  SetErrorLevel $GuardStatus
  IfSilent +2
    MessageBox MB_OK|MB_ICONSTOP "${message}  ($GuardStatus)"
  Abort
!macroend

!macro Initialize
  StrCpy $GuardStatus 60
  ${IfNot} ${RunningX64}
    !insertmacro Stop "需要 Windows x64"
  ${EndIf}
  SetRegView 64
  SetShellVarContext all
  StrCpy $INSTDIR "$PROGRAMFILES64\EasyTier Orbit"
  System::Call 'kernel32::CreateMutexW(p 0,i 0,w "Global\EasyTierOrbit07Installing")p.r1 ?e'
  Pop $2
  StrCpy $SetupMutex $1
  ${If} $1 = 0
  ${OrIf} $2 = 183
    StrCpy $GuardStatus 61
    !insertmacro Stop "请先完成另一个安装操作"
  ${EndIf}
!macroend

Function .onInit
  !insertmacro Initialize
FunctionEnd

Function un.onInit
  !insertmacro Initialize
FunctionEnd

!macro LoadGuard
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "OrbitGuard.exe"
!macroend

!macro Guard task
  ClearErrors
  ExecWait '"$PLUGINSDIR\OrbitGuard.exe" ${task} "$INSTDIR"' $GuardStatus
  IfErrors 0 +2
    StrCpy $GuardStatus 62
!macroend

Section
  StrCpy $INSTDIR "$PROGRAMFILES64\EasyTier Orbit"
  StrCpy $Upgrade 0
  ${GetParameters} $3
  ClearErrors
  ${GetOptions} $3 "/ORBITUPDATE" $4
  StrCpy $5 0
  ${IfNot} ${Errors}
    StrCpy $5 150
  ${EndIf}
  wait_for_desktop:
  System::Call 'kernel32::OpenMutexW(i 0x100000,i 0,w "Local\EasyTierOrbit07Desktop")p.r1 ?e'
  Pop $2
  ${If} $1 != 0
    System::Call 'kernel32::CloseHandle(p r1)'
    ${If} $5 > 0
      IntOp $5 $5 - 1
      Sleep 100
      Goto wait_for_desktop
    ${EndIf}
    StrCpy $GuardStatus 67
    !insertmacro Stop "请先从设置或托盘退出 EasyTier Orbit"
  ${ElseIf} $2 != 2
    StrCpy $GuardStatus 67
    !insertmacro Stop "无法确认客户端已退出"
  ${EndIf}
  ClearErrors
  ReadRegStr $0 HKLM "${KEY}" "DisplayVersion"
  ${IfNot} ${Errors}
    ${If} $0 != "0.7.3"
      StrCpy $GuardStatus 63
      !insertmacro Stop "只支持从 0.7.3 升级。已阻止降级、重复安装或不兼容升级"
    ${EndIf}
    StrCpy $Upgrade 1
    IfFileExists "$SMPROGRAMS\EasyTier Orbit.lnk" shortcut_clear
    StrCpy $GuardStatus 64
    !insertmacro Stop "旧版开始菜单快捷方式缺失"
  ${EndIf}
  IfFileExists "$SMPROGRAMS\EasyTier Orbit.lnk" 0 shortcut_clear
    StrCpy $GuardStatus 64
    !insertmacro Stop "开始菜单中已存在同名快捷方式"
  shortcut_clear:
  !insertmacro LoadGuard
  ${If} $Upgrade = 1
    !insertmacro Guard reserve_update
  ${Else}
    !insertmacro Guard reserve
  ${EndIf}
  ${If} $GuardStatus = 70
    !insertmacro Stop "轻量版未找到兼容的系统级 WebView2。请改用完整版安装包"
  ${EndIf}
  ${If} $GuardStatus != 0
    !insertmacro Stop "目标目录已存在，或无法创建受保护的安装目录"
  ${EndIf}
  ClearErrors
  SetOverwrite try
  !include "files.nsh"
  WriteUninstaller "$INSTDIR.0.8.0.installing\Uninstall.exe"
  SetOutPath "$PLUGINSDIR"
  IfErrors incomplete
  DetailPrint "正在校验应用、运行库与原版内核…"
  ${If} $Upgrade = 1
    DetailPrint "正在验证旧版文件并升级，已启用的服务可能暂时离线…"
    !insertmacro Guard upgrade
    ${If} $GuardStatus != 0
      Push $GuardStatus
      !insertmacro Guard rollback
      Pop $GuardStatus
      ${If} $GuardStatus = 79
        !insertmacro Stop "升级未完成且自动恢复失败。请保留原目录及备份并检查服务状态"
      ${EndIf}
      !insertmacro Stop "升级未完成。请检查旧版文件、服务状态和占用情况"
    ${EndIf}
    SetErrorLevel 0
    Goto finished
  ${EndIf}
  !insertmacro Guard publish
  ${If} $GuardStatus != 0
    Goto incomplete_with_code
  ${EndIf}
  ClearErrors
  SetOutPath "$INSTDIR"
  CreateShortcut "$SMPROGRAMS\EasyTier Orbit.lnk" "$INSTDIR\easytier-orbit.exe"
  WriteRegStr HKLM "${KEY}" "DisplayName" "EasyTier Orbit"
  WriteRegStr HKLM "${KEY}" "DisplayVersion" "0.8.0"
  WriteRegStr HKLM "${KEY}" "DisplayIcon" "$INSTDIR\easytier-orbit.exe"
  WriteRegStr HKLM "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKLM "${KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKLM "${KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${KEY}" "NoRepair" 1
  WriteRegDWORD HKLM "${KEY}" "EstimatedSize" ${TOTAL_KIB}
  IfErrors register_error
  SetErrorLevel 0
  Goto finished
  incomplete:
    StrCpy $GuardStatus 65
  incomplete_with_code:
    Push $GuardStatus
    !insertmacro Guard rollback
    Pop $GuardStatus
    !insertmacro Stop "校验未完成，请检查可用空间及安装包"
  register_error:
    SetOutPath "$PLUGINSDIR"
    Delete "$SMPROGRAMS\EasyTier Orbit.lnk"
    DeleteRegKey HKLM "${KEY}"
    !insertmacro Guard remove
    StrCpy $GuardStatus 66
    !insertmacro Stop "无法添加安装记录"
  finished:
SectionEnd

Section "Uninstall"
  StrCpy $INSTDIR "$PROGRAMFILES64\EasyTier Orbit"
  System::Call 'kernel32::OpenMutexW(i 0x100000,i 0,w "Local\EasyTierOrbit07Desktop")p.r1 ?e'
  Pop $2
  ${If} $1 != 0
  ${OrIf} $2 != 2
    StrCpy $GuardStatus 67
    !insertmacro Stop "请先从设置或托盘退出 EasyTier Orbit"
  ${EndIf}
  ReadRegStr $0 HKLM "${KEY}" "InstallLocation"
  ReadRegStr $1 HKLM "${KEY}" "DisplayVersion"
  ${If} $0 != $INSTDIR
  ${OrIf} $1 != "0.8.0"
    StrCpy $GuardStatus 68
    !insertmacro Stop "安装记录与当前版本不符"
  ${EndIf}
  !insertmacro LoadGuard
  !insertmacro Guard verify
  ${If} $GuardStatus != 0
    !insertmacro Stop "安装目录已变化，已停止卸载"
  ${EndIf}
  ClearErrors
  ExecWait '"$INSTDIR\easytier-orbit.exe" --remove-service' $GuardStatus
  IfErrors 0 +2
    StrCpy $GuardStatus 69
  ${If} $GuardStatus != 0
    !insertmacro Stop "服务未能安全移除，请先检查服务状态"
  ${EndIf}
  !insertmacro Guard remove
  ${If} $GuardStatus != 0
    !insertmacro Stop "文件占用或校验异常，请关闭相关程序"
  ${EndIf}
  Delete "$SMPROGRAMS\EasyTier Orbit.lnk"
  DeleteRegKey HKLM "${KEY}"
  SetErrorLevel 0
SectionEnd
