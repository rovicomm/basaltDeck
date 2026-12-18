# Build dist\basalt_deck.exe: one windowed exe with Python, the deps and
# hidapi.dll inside. Started with no arguments it drives the deck from the tray.
#   powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# venv, pillow/streamdeck/pystray and hidapi.dll
& "$PSScriptRoot\setup.ps1" -NoRun

$py = "$PSScriptRoot\deckvenv\Scripts\python.exe"
& $py -m pip install -q pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller failed" }

# the exe icon is the tray icon, drawn by the script itself
New-Item -ItemType Directory -Force build | Out-Null
& $py -c "import basalt_deck as b; b.tray_icon(True, 256).save('build/basalt_deck.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(256,256)])"
if ($LASTEXITCODE -ne 0) { throw "icon render failed" }

# pystray picks its backend by dynamic import, so name it for PyInstaller.
# Paths in the flags are relative to --specpath (build\), hence the ..\
& $py -m PyInstaller --noconfirm --clean --onefile --noconsole `
    --name basalt_deck --icon basalt_deck.ico `
    --add-binary "..\hidapi.dll;." --hidden-import pystray._win32 `
    --specpath build --workpath build --distpath dist basalt_deck.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Write-Host "built $PSScriptRoot\dist\basalt_deck.exe"
