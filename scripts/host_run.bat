@echo off
cd /d C:\projac\TraderAIG
"C:\Users\drsauce85\AppData\Local\Programs\Python\Python311\python.exe" -m scripts.traderaig_host run >> logs\host.out.log 2>> logs\host.err.log
