# Φτιάχνει το GoldSeeker-Setup για Windows στον δικό σου υπολογιστή, χωρίς λεπτά GitHub Actions.
# Χρειάζεται: Python 3.13, Node.js 22 και (για το Setup.exe) Inno Setup 6.
# Χωρίς Inno Setup βγαίνει μόνο το portable zip.
# Εκτέλεση: διπλό κλικ στο desktop\build-windows.bat
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Yellow }
function Check($what) { if ($LASTEXITCODE -ne 0) { Write-Host "Απέτυχε: $what" -ForegroundColor Red; exit 1 } }

Step "Έλεγχος εργαλείων"
$python = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    try { & py -3.13 --version *> $null; if ($LASTEXITCODE -eq 0) { $python = @("py", "-3.13") } } catch { }
}
if (-not $python -and (Get-Command python -ErrorAction SilentlyContinue)) {
    try { $v = & python -c "import sys; print('%d.%d' % sys.version_info[:2])"; if ($v -eq "3.13") { $python = @("python") } } catch { }
}
if (-not $python) {
    Write-Host "Λείπει η Python 3.13. Εγκατάσταση: winget install Python.Python.3.13" -ForegroundColor Red
    exit 1
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    Write-Host "Λείπει το Node.js. Εγκατάσταση: winget install OpenJS.NodeJS.LTS" -ForegroundColor Red
    exit 1
}
$inno = (Get-Command iscc -ErrorAction SilentlyContinue) -or
    (Test-Path "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") -or
    (Test-Path "$env:ProgramFiles\Inno Setup 6\ISCC.exe")
if (-not $inno) {
    Write-Host "Δεν βρέθηκε Inno Setup 6: θα βγει μόνο το portable zip." -ForegroundColor DarkYellow
    Write-Host "Για το Setup.exe: winget install JRSoftware.InnoSetup" -ForegroundColor DarkYellow
}

Step "Περιβάλλον Python (.build-venv)"
$venvPy = Join-Path $root ".build-venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    $cmd = $python[0]; $args0 = @($python | Select-Object -Skip 1)
    & $cmd @args0 -m venv .build-venv; Check "δημιουργία venv"
}
& $venvPy -m pip install --upgrade pip --quiet; Check "pip"
& $venvPy -m pip install -r backend\requirements.txt -r desktop\requirements.txt --quiet; Check "βιβλιοθήκες Python"

Step "Βιβλιοθήκες frontend (npm ci)"
& npm ci --prefix frontend --no-audit --no-fund; Check "npm ci"

Step "Build της εφαρμογής"
& $venvPy desktop\build.py; Check "build"

Step "Γρήγορος έλεγχος (ξεκινά την εφαρμογή και ελέγχει σελίδες και API)"
& $venvPy desktop\smoke_test.py; Check "έλεγχος"

Step "Έτοιμο"
Get-ChildItem dist -File | Where-Object { $_.Name -like "GoldSeeker-*" } | ForEach-Object { Write-Host "  $($_.FullName)" -ForegroundColor Green }
