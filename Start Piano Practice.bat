@echo off
rem Starts the background server (server.pyw, no window) if it isn't already running,
rem then opens the app in Chrome. The server stops when you restart the PC - just run this again.
start "" pythonw "%~dp0server.pyw"
timeout /t 1 /nobreak >nul
start "" chrome "http://localhost:8777/piano-practice.html"
