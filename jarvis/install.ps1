# Installs Jarvis for the current user. Safe to run again to update.
$ErrorActionPreference = 'Stop'
$home_ = Join-Path $env:LOCALAPPDATA 'Jarvis'
$python = Join-Path $home_ 'app\Scripts\python.exe'
$model = 'lfm3'

function Step($text) { Write-Host "`n$text" -ForegroundColor Cyan }
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed. Nothing else was changed." } }
function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Find-Python {
    foreach ($version in '3.12', '3.13', '3.11') {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            $found = & { $ErrorActionPreference = 'Continue'; py "-$version" -c 'import sys; print(sys.executable)' 2>$null }
            if ($LASTEXITCODE -eq 0 -and $found) { return $found }
        }
    }
}

try {
    Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$home_\*" } | Stop-Process

    if (-not (Test-Path $python)) {
        Step 'Finding Python'
        $base = Find-Python
        if (-not $base) {
            winget install --id Python.Python.3.12 --exact --scope user --accept-source-agreements --accept-package-agreements
            Update-Path
            $base = Find-Python
            if (-not $base) { throw 'Python 3.12 could not be installed. Get it from python.org, then run this again.' }
        }
        & $base -m venv (Join-Path $home_ 'app'); Check 'Setting up Python'
    }

    Step 'Installing Jarvis'
    & $python -m pip install --quiet --upgrade $PSScriptRoot; Check 'Installing Jarvis'
    # An update can keep the same version number, so always replace Jarvis itself.
    & $python -m pip install --quiet --force-reinstall --no-deps $PSScriptRoot; Check 'Installing Jarvis'

    Step 'Downloading the speech models'
    & $python -m jarvis --setup; Check 'Downloading the speech models'

    if (-not $env:JARVIS_SKIP_MODEL) {
        Step 'Installing the local AI model (about 1 GB)'
        if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
            winget install --id Ollama.Ollama --exact --accept-source-agreements --accept-package-agreements
            Update-Path
        }
        if (Get-Command ollama -ErrorAction SilentlyContinue) {
            ollama pull $model
            if ($LASTEXITCODE -ne 0) { Write-Warning "The model did not download. Later, run: ollama pull $model" }
        } else {
            Write-Warning 'Ollama did not install, so only common commands will work. Get it from ollama.com.'
        }
    }

    $menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Jarvis.lnk'
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($menu)
    $link.TargetPath = Join-Path $home_ 'app\Scripts\pythonw.exe'
    $link.Arguments = '-m jarvis'
    $link.WorkingDirectory = $home_
    $link.Save()
    if (-not $env:JARVIS_SKIP_MODEL) { Start-Process $menu }

    Step 'Done. Say "Hey Jarvis", or press Ctrl+Alt+J.'
} catch {
    Write-Host "`n$_" -ForegroundColor Red
    exit 1
}
