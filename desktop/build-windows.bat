@echo off
rem Double-click: builds GoldSeeker for Windows on this PC.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build-windows.ps1"
pause
