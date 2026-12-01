@echo off
REM SectorZero - remove the Desktop and Start Menu shortcuts (the project folder is left as it is)
powershell -NoProfile -Command ^
  "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {" ^
  "  $p = Join-Path $dir 'SectorZero.lnk'; if (Test-Path $p) { Remove-Item $p } }"
echo SectorZero shortcuts removed.
pause
