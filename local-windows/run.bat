@echo off
title SaudaLabs - Local AI Conversation Exporter
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py
%PY% ai_exporter.py
pause
