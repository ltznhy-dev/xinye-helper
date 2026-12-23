@echo off
chcp 65001 >nul
echo ================================================
echo   新叶助手-交子不烧心 · Windows 一键打包工具
echo ================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_exe.ps1"
echo.
pause
