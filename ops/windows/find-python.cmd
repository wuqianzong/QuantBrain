@echo off
rem Sets QB_PYTHON to the Python that runs QuantBrain on Windows.
rem Order: an existing QB_PYTHON, the project .venv, a "QuantBrain" conda env,
rem then the Python launcher (py) or python on PATH.
if defined QB_PYTHON if exist "%QB_PYTHON%" goto :eof
set "QB_PYTHON="
set "QB_PROJECT_DIR=%~dp0..\.."
for %%P in (
  "%QB_PROJECT_DIR%\.venv\Scripts\python.exe"
  "%USERPROFILE%\miniconda3\envs\QuantBrain\python.exe"
  "%USERPROFILE%\anaconda3\envs\QuantBrain\python.exe"
  "%LOCALAPPDATA%\miniconda3\envs\QuantBrain\python.exe"
  "%ProgramData%\miniconda3\envs\QuantBrain\python.exe"
) do if not defined QB_PYTHON if exist %%P set "QB_PYTHON=%%~fP"
if defined QB_PYTHON goto :eof
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "QB_PYTHON=%%P"
if defined QB_PYTHON goto :eof
for /f "delims=" %%P in ('where python 2^>nul') do if not defined QB_PYTHON set "QB_PYTHON=%%P"
