@echo off
rem Double-click or run "run.cmd" to start the Boat Health Console without Docker.
rem "run.cmd -Stop" stops a previous run. This wrapper only bypasses PowerShell's script policy for run.ps1.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
