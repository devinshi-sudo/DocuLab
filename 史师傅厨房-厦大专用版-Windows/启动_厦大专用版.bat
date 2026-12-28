@echo off
chcp 65001 >nul
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
title 史师傅厨房 - 厦大专用版 Windows x64
if not exist "runtime\python.exe" goto missing
"runtime\python.exe" -I -B -X utf8 "DocuLab.py"
if errorlevel 1 goto failed
rem 服务已关闭或已在运行
popd
exit /b 0
:missing
echo 请先完整解压 ZIP，再双击启动文件。
:failed
echo 操作未完成，请查看上方信息及使用说明。
pause
popd
exit /b 1
