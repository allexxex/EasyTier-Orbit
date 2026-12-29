@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ORBIT_HUB_DIR=%~dp0"
set "ORBIT_HUB_PRINT="
if not "%~2"=="" goto usage
if "%~1"=="" goto verify
if /i not "%~1"=="--print" goto usage
set "ORBIT_HUB_PRINT=1"

:verify
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -STA -Command ^
  "$ErrorActionPreference='Stop'; try {" ^
  "$dir=$env:ORBIT_HUB_DIR; if ($dir -notmatch '^[A-Za-z]:\\') { throw 'local' };" ^
  "$run=Join-Path $dir 'install-relay.sh'; $sums=Join-Path $dir 'SHA256SUMS';" ^
  "foreach ($path in $run,$sums) { $f=Get-Item -LiteralPath $path -Force; if ($f.PSIsContainer -or $f.Length -eq 0 -or $f.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) { throw 'file' } };" ^
  "$lines=@([IO.File]::ReadAllLines($sums) -cmatch '\A[0-9a-fA-F]{64}  install-relay\.sh\z');" ^
  "if ($lines.Count -ne 1) { throw 'manifest' }; $hash=$lines[0].Substring(0,64).ToLowerInvariant();" ^
  "if ((Get-FileHash -LiteralPath $run -Algorithm SHA256).Hash -ne $hash) { throw 'digest' };" ^
  "} catch { [Console]::Error.WriteLine('Check install-relay.sh and SHA256SUMS in this folder. No command copied.'); exit 1 };" ^
  "$q=[char]39; $cmd='echo '+$q+$hash+'  /root/install-relay.sh'+$q+' | sha256sum -c - && bash /root/install-relay.sh';" ^
  "if ($env:ORBIT_HUB_PRINT) { [Console]::WriteLine($cmd); exit 0 };" ^
  "try { Set-Clipboard -Value $cmd } catch { [Console]::Error.WriteLine('Cannot copy. Run Copy-Relay-Command.cmd --print instead.'); exit 1 };" ^
  "Write-Host 'Command copied. Upload install-relay.sh to /root/install-relay.sh with Xftp in binary mode.'; Write-Host 'For offline setup, also upload the original EasyTier Linux x86_64 v2.6.4 ZIP to /root/ if required.'; Write-Host 'Check the target host, then paste into its root shell in Xshell and press Enter.'"
set "rc=%errorlevel%"
if not defined ORBIT_HUB_PRINT pause
exit /b %rc%

:usage
echo Usage: Copy-Relay-Command.cmd [--print] 1>&2
exit /b 2
