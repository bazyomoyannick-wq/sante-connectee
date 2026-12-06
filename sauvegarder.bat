@echo off
rem Sauvegarde de la base Santé connectée (à planifier chaque nuit, voir la notice)
cd /d C:\sante_connectee
if not exist sauvegardes mkdir sauvegardes
call venv\Scripts\activate.bat
cd django
python manage.py sauvegarder >> C:\sante_connectee\sauvegardes\journal_sauvegardes.txt 2>&1
