# Sets up Claude Overlay: a Python environment with PySide6, and a Start Menu
# shortcut that opens the overlay with no console window.
# Run from this folder:  powershell -ExecutionPolicy Bypass -File install.ps1
# Add -Startup to also open it when you log in.
param([switch]$Startup)
$ErrorActionPreference = "Stop"
$dir = $PSScriptRoot

if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    Write-Warning "The claude command was not found. Install Claude Code and log in first: https://claude.com/claude-code"
}

# Create .venv with uv if available, otherwise with an installed Python.
# (A bare `python` may be the Microsoft Store stub, so check it really runs.)
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv venv --allow-existing "$dir\.venv"
    if ($LASTEXITCODE) { throw "uv could not create the environment." }
    uv pip install --python "$dir\.venv\Scripts\python.exe" -r "$dir\requirements.txt"
} else {
    $py = $null
    if (Get-Command py -ErrorAction SilentlyContinue) { $py = @("py", "-3") }
    elseif ((Get-Command python -ErrorAction SilentlyContinue) -and (& python -c "print(1)" 2>$null) -eq "1") { $py = @("python") }
    if (-not $py) {
        throw "Python was not found. Install Python 3.10 or later from https://www.python.org/downloads/ (or install uv), then run this again."
    }
    $pyArgs = @($py | Select-Object -Skip 1) + @("-m", "venv", "$dir\.venv")
    & $py[0] @pyArgs
    if ($LASTEXITCODE) { throw "Python could not create the environment." }
    & "$dir\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "$dir\requirements.txt"
}
if ($LASTEXITCODE) { throw "Installing PySide6 failed. See the messages above." }
& "$dir\.venv\Scripts\python.exe" -c "import PySide6"
if ($LASTEXITCODE) { throw "PySide6 did not install correctly for this Python." }

# Point the shortcut at the base interpreter's pythonw.exe. Some venv launchers
# start a hidden console; overlay.py adds .venv's packages to its path itself.
$home_line = Get-Content "$dir\.venv\pyvenv.cfg" | Where-Object { $_ -match '^home\s*=' }
$pythonw = Join-Path ($home_line -replace '^home\s*=\s*', '').Trim() "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = "$dir\.venv\Scripts\pythonw.exe" }

$shell = New-Object -ComObject WScript.Shell
$targets = @([Environment]::GetFolderPath("Programs"))
if ($Startup) { $targets += [Environment]::GetFolderPath("Startup") }
foreach ($folder in $targets) {
    $lnk = $shell.CreateShortcut("$folder\Claude Overlay.lnk")
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = "`"$dir\overlay.py`""
    $lnk.WorkingDirectory = $dir
    $lnk.Description = "Claude Overlay (Alt+C)"
    $lnk.Save()
    Write-Host "Shortcut created: $folder\Claude Overlay.lnk"
}
Write-Host "Done. Open 'Claude Overlay' from the Start Menu, then press Alt+C to show or hide it."
