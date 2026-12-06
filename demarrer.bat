@echo off
cd /d C:\sante_connectee
call venv\Scripts\activate.bat
cd django
python manage.py runserver 0.0.0.0:8000
pause