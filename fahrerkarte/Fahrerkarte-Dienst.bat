@echo off
rem Fahrerkarten-Dienst fuer die CRM. Fuer Autostart: Verknuepfung in shell:startup ablegen.
python -c "import smartcard" 2>nul || python -m pip install pyscard
python "%~dp0fahrerkarte.py" --dienst %*
pause
