@echo off
rem SENSEX copy of the app: own recorder, data folder (data\sensex), chart port 8766, paper trades.
rem Open http://localhost:8502 . The NIFTY app (port 8501) can run at the same time.
cd /d "%~dp0"
set LIVE_UNDERLYING=SENSEX
".venv\Scripts\python.exe" -m streamlit run app\streamlit_app.py --server.port 8502
