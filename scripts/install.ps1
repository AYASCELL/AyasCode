# AyasCode Windows Kurulum Betigi
# PowerShell 5.1 & 7+ uyumlu

param(
    [switch]$NoPip,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$msg) {
    Write-Host "[AyasCode] $msg" -ForegroundColor Cyan
}

function Write-Success([string]$msg) {
    Write-Host "[OK] $msg" -ForegroundColor Green
}

function Write-WarnMsg([string]$msg) {
    Write-Host "[UYARI] $msg" -ForegroundColor Yellow
}

function Write-FailMsg([string]$msg) {
    Write-Host "[HATA] $msg" -ForegroundColor Red
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "             AyasCode CLI Kurulum Sihirbazi               " -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Repo dizini tespiti
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ScriptDir) {
    $ScriptDir = $PSScriptRoot
}
$RepoDir = (Resolve-Path (Join-Path $ScriptDir "..")).Path
Write-Step "Calisma dizini: $RepoDir"

# 2. Python 3.10+ tespiti
$PythonCmd = $null
$PyCandidates = @("python", "py", "python3")

foreach ($cand in $PyCandidates) {
    $found = Get-Command $cand -ErrorAction SilentlyContinue
    if ($found) {
        $pyCode = "import sys; print(sys.version_info.major, sys.version_info.minor)"
        try {
            $verStr = ""
            if ($cand -eq "py") {
                $verStr = (py -3 -c $pyCode 2>$null)
            } else {
                $verStr = (& $cand -c $pyCode 2>$null)
            }
            if ($verStr) {
                $verStr = ($verStr | Out-String).Trim()
                $vParts = $verStr -split "\s+"
                if ($vParts.Length -ge 2) {
                    $major = [int]$vParts[0]
                    $minor = [int]$vParts[1]
                    if ($major -ge 3 -and $minor -ge 10) {
                        $PythonCmd = $cand
                        Write-Success "Uyumlu Python bulundu: $cand ($major.$minor)"
                        break
                    }
                }
            }
        } catch {
            # Diger adayi dene
        }
    }
}

if (-not $PythonCmd) {
    Write-FailMsg "Python 3.10 veya daha guncel bir surum bulunamadi!"
    Write-Host "Lutfen Python 3.10+ yukleyin: https://www.python.org/downloads/" -ForegroundColor Yellow
    exit 1
}

# 3. PATH Ortam Degiskeni Kontrolu & Ekleme
Write-Step "PATH ortam degiskeni kontrol ediliyor..."
$UserPath = [Environment]::GetEnvironmentVariable("PATH", "User")
$PathEntries = @()
if ($UserPath) {
    $PathEntries = $UserPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" } | ForEach-Object { $_.Trim() }
}

# Python Scripts dizini tespiti (pip ayascode.exe uyarisi ve global erisim icin)
$pyScriptsDir = $null
try {
    $pyScriptsCode = "import os, sysconfig; print(sysconfig.get_path('scripts', 'nt_user') if 'nt_user' in sysconfig.get_scheme_names() else sysconfig.get_path('scripts'))"
    if ($PythonCmd -eq "py") {
        $pyScriptsDir = (py -3 -c $pyScriptsCode 2>$null)
    } else {
        $pyScriptsDir = (& $PythonCmd -c $pyScriptsCode 2>$null)
    }
    if ($pyScriptsDir) {
        $pyScriptsDir = ($pyScriptsDir | Out-String).Trim()
    }
} catch {
    $pyScriptsDir = $null
}

$dirsToAdd = @($RepoDir)

if ($pyScriptsDir -and $pyScriptsDir.Trim() -ne "") {
    if (-not (Test-Path $pyScriptsDir)) {
        try {
            New-Item -ItemType Directory -Path $pyScriptsDir -Force | Out-Null
        } catch {}
    }
    $dirsToAdd += $pyScriptsDir
}

$updatedPathEntries = @($PathEntries)
$pathModified = $false

foreach ($dir in $dirsToAdd) {
    $alreadyIn = $false
    foreach ($p in $PathEntries) {
        try {
            if ([System.IO.Path]::GetFullPath($p) -eq [System.IO.Path]::GetFullPath($dir)) {
                $alreadyIn = $true
                break
            }
        } catch {}
    }
    if (-not $alreadyIn) {
        $updatedPathEntries += $dir
        $pathModified = $true
        Write-Step "Kullanici PATH degiskenine ekleniyor: $dir"
    }
}

if ($pathModified) {
    $NewUserPath = ($updatedPathEntries -join ";")
    [Environment]::SetEnvironmentVariable("PATH", $NewUserPath, "User")
    Write-Success "Kullanici PATH guncellendi."
} else {
    Write-Success "Gerekli dizinler zaten kullanici PATH icinde mevcut."
}

# Mevcut PowerShell oturumunun PATH degiskenini de guncelle
foreach ($dir in $dirsToAdd) {
    if ($env:PATH -notlike "*$dir*") {
        $env:PATH = "$dir;$env:PATH"
    }
}

# 4. Istege bagli pip gelistirici paketi
if (-not $NoPip) {
    try {
        $pipVer = & $PythonCmd -m pip --version 2>$null
        if ($pipVer) {
            Write-Step "Pip tespit edildi; yerel paket eslemesi yapiliyor (pip install -e . --no-deps)..."
            & $PythonCmd -m pip install -e $RepoDir --no-deps --no-warn-script-location --quiet
            Write-Success "Pip gelistirici paketi kuruldu."
        }
    } catch {
        Write-WarnMsg "Pip kurulumu atlandi."
    }
}

# 5. Baslatici dosyalarini dogrula
$BatLauncher = Join-Path $RepoDir "ayascode.bat"
$PyScript = Join-Path $RepoDir "ayascode.py"

if ((-not (Test-Path $BatLauncher)) -or (-not (Test-Path $PyScript))) {
    Write-FailMsg "Kritik dosyalar eksik: ayascode.bat veya ayascode.py bulunamadi!"
    exit 1
}

# 6. Sistem Tanilama Kontrolu (--doctor)
Write-Step "AyasCode sistem kontrolu calistiriliyor..."
Write-Host ""
if ($PythonCmd -eq "py") {
    py -3 $PyScript --doctor
} else {
    & $PythonCmd $PyScript --doctor
}
$DoctorExitCode = $LASTEXITCODE

Write-Host ""
if ($DoctorExitCode -eq 0) {
    Write-Success "AyasCode basariyla kuruldu ve dogrulandi!"
    Write-Host ""
    Write-Host "==========================================================" -ForegroundColor Green
    Write-Host "               Simdi Ne Yapmaniz Gerekiyor?               " -ForegroundColor Green
    Write-Host "==========================================================" -ForegroundColor Green
    Write-Host "[ONEMLI] Windows kurali geregi acik olan BU terminal yeni PATH kaydini henuz gormez!" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Secenek 1 (Onerilen - Temiz Baslangic):" -ForegroundColor White
    Write-Host "  1. Bu terminali KAPATIN ve YENI bir PowerShell veya CMD terminali acin." -ForegroundColor Cyan
    Write-Host "  2. Herhangi bir dizinden 'ayascode --doctor' yazarak test edin." -ForegroundColor White
    Write-Host ""
    Write-Host "Secenek 2 (Ayni Terminalde Devam Etmek Icin):" -ForegroundColor White
    Write-Host "  - Bu proje klasorunde '.\ayascode --doctor' veya '.\ayascode' calistirin." -ForegroundColor Cyan
    Write-Host "  - Veya bu terminalde PATH'i hemen yenilemek icin:" -ForegroundColor Gray
    Write-Host '      $env:PATH = [Environment]::GetEnvironmentVariable("PATH","User") + ";" + $env:PATH' -ForegroundColor Gray
    Write-Host ""
    Write-Host "Ilk Kodlama Oturumu:" -ForegroundColor White
    Write-Host "  1. Bir API anahtari tanimlayin (veya yerel model secin):" -ForegroundColor White
    Write-Host '     - AyasCode icinde:         /key <api-anahtariniz>' -ForegroundColor Gray
    Write-Host '     - Veya ortam degiskeni:    setx OPENAI_API_KEY "anahtariniz"' -ForegroundColor Gray
    Write-Host '     - Veya ucretsiz Ollama:    /provider ollama' -ForegroundColor Gray
    Write-Host "  2. 'ayascode' yazarak yapay zeka ile kodlamaya baslayin!" -ForegroundColor White
    Write-Host ""
    Write-Host "Kaldirmak isterseniz:" -ForegroundColor White
    Write-Host '  powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1 -Wipe' -ForegroundColor Gray
    Write-Host "==========================================================" -ForegroundColor Green
    Write-Host ""
} else {
    Write-WarnMsg "Kurulum tamamlandi ancak --doctor uyarisi verdi."
}
