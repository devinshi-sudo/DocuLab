@echo off
chcp 65001 >nul
cd /d "%~dp0"
title DocuLab (ShiShiFu Kitchen) v4.1.0
echo ==================================================
echo   Starting DocuLab v4.1.0 (Windows)
echo   Tip: Minimize this window while using DocuLab.
echo   (Or double-click "静默启动_Windows.vbs" for no console window)
echo ==================================================

REM 1. Prefer Windows Python Launcher (works even if Python is not in PATH)
py -3 --version >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0DocuLab.py"
    goto :check_err
)

REM 2. Try python in PATH (verify it is real Python 3, not the Windows Store stub)
python --version 2>nul | findstr /B "Python 3" >nul
if %errorlevel%==0 (
    python "%~dp0DocuLab.py"
    goto :check_err
)

REM 3. Fallback to Windows registered .py association
"%~dp0DocuLab.py"

:check_err
if not %errorlevel%==0 (
    echo.
    echo [Error] Python 3.8+ not found. Please install Python from python.org and check "Add Python to PATH".
    pause
)
