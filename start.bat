@echo off
rem Double-click to start the AI Exam Checker. Keep this window open while you use it.
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m streamlit run ui.py
pause
