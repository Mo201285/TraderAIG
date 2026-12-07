@echo off
REM TAIG-Lab-AutoGen weekly wrapper (lab-auto-generation bundle §9).
REM Runs one generation cycle from the device-main code against the LIVE
REM checkout's data dir. The scheduled task (created at the merge tap)
REM runs this file; never run it by hand against a live registry
REM without --dry-run.
setlocal
set REPO=C:\Users\Administrator\device-main
set DATA=C:\projac\TraderAIG\research\strategy_lab\data
set PY=C:\projac\TraderAIG\.venv\Scripts\python.exe
%PY% %REPO%\scripts\run_lab_autogen.py --data-dir %DATA% --repo-root %REPO% >> C:\Users\Administrator\lab-autogen.log 2>&1
endlocal
