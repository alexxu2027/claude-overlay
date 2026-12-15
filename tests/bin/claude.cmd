@echo off
rem Fake `claude` for tests. Like an npm install, it is a .cmd wrapper.
"%~dp0..\..\.venv\Scripts\python.exe" "%~dp0..\fake_claude.py" %*
