@echo off
REM SectorZero - install as a desktop app (adds Desktop and Start Menu shortcuts)
cd /d "%~dp0"
if not exist .venv (
  echo Setting up for the first time...
  py -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -q -r requirements.txt
)
.venv\Scripts\python app\make_icon.py >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$root = (Resolve-Path '.').Path;" ^
  "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {" ^
  "  $s = $ws.CreateShortcut((Join-Path $dir 'SectorZero.lnk'));" ^
  "  $s.TargetPath = Join-Path $root '.venv\Scripts\pythonw.exe';" ^
  "  $s.Arguments = '\"' + (Join-Path $root 'app\launcher.pyw') + '\"';" ^
  "  $s.WorkingDirectory = $root;" ^
  "  $s.IconLocation = Join-Path $root 'app\sectorzero.ico';" ^
  "  $s.Description = 'SectorZero - deleted-file and metadata recovery trainer';" ^
  "  $s.Save() }"
echo.
echo SectorZero is installed. Open it from the Desktop icon or the Start Menu.
echo To remove it, run uninstall_app.bat.
pause
