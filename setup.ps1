# Basalt -> Stream Deck XL bootstrap. Run on the machine the deck is plugged into:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
# -NoRun stops after the bootstrap (build.ps1 uses it).
param([switch]$NoRun)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. the daemon itself ships next to this script
if (-not (Test-Path basalt_deck.py)) { throw "basalt_deck.py is missing - it should sit next to setup.ps1" }

# 2. venv + deps (offline fallback: wheelhouse/ next to this script)
if (-not (Test-Path deckvenv\Scripts\python.exe)) { py -3 -m venv deckvenv }
$pip = "$PSScriptRoot\deckvenv\Scripts\pip.exe"
& $pip install -q pillow streamdeck pystray
if ($LASTEXITCODE -ne 0) {
    & $pip install -q --no-index --find-links "$PSScriptRoot\wheelhouse" pillow streamdeck pystray
}

# 3. hidapi.dll - streamdeck's USB transport loads it via ctypes from the CWD
if (-not (Test-Path hidapi.dll)) {
    $found = Get-ChildItem -Path "$env:ProgramFiles\Elgato", "${env:ProgramFiles(x86)}\Elgato" `
        -Recurse -Filter hidapi.dll -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) {
        Copy-Item $found.FullName .
    } else {
        Invoke-WebRequest -Uri https://github.com/libusb/hidapi/releases/download/hidapi-0.16.0/hidapi-win.zip -OutFile hidapi.zip
        Expand-Archive hidapi.zip -DestinationPath hidapi_x
        $dll = Get-ChildItem -Path hidapi_x -Recurse -Filter hidapi.dll | Select-Object -First 1
        if (-not $dll) { throw "no hidapi.dll in the release zip - say so and I'll switch to the WSL/usbipd route" }
        Copy-Item $dll.FullName .
        Remove-Item hidapi.zip, hidapi_x -Recurse
    }
}

# 4. run in the foreground; Ctrl-C stops it
if ($NoRun) { return }
& "$PSScriptRoot\deckvenv\Scripts\python.exe" basalt_deck.py --push
