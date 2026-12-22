# AyasCode Windows Kaldirma (Uninstall) Betigi
# PowerShell 5.1 & 7+ uyumlu

param(
    [switch]$KeepConfig,
    [switch]$Wipe,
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
Write-Host "             AyasCode CLI Kaldirma Sihirbazi              " -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Repo dizini tespiti
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ScriptDir) {
    $ScriptDir = $PSScriptRoot
}
$RepoDir = (Resolve-Path (Join-Path $ScriptDir "..")).Path
Write-Step "Hedef dizin: $RepoDir"

# 2. PATH Ortam Degiskeninden Kaldirma
Write-Step "Kullanici PATH ortam degiskeni temizleniyor..."
$UserPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if ($UserPath) {
    $PathEntries = $UserPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" } | ForEach-Object { $_.Trim() }
    $FilteredEntries = @()
    $RemovedCount = 0

    foreach ($entry in $PathEntries) {
        try {
            $entryFull = [System.IO.Path]::GetFullPath($entry)
            $isAyasRepo = ($entryFull -eq [System.IO.Path]::GetFullPath($RepoDir))
            $hasAyasName = ($entry -like "*AyasCode*" -or $entry -like "*ayascode*")
            $isProtected = ($entry.ToLower() -like "*antigravity*" -or $entry.ToLower() -like "*\agy*" -or $entry.ToLower() -like "*\.gemini*")

            if ($isAyasRepo -and $hasAyasName -and (-not $isProtected)) {
                $RemovedCount++
                continue
            }
        } catch {}
        $FilteredEntries += $entry
    }

    if ($RemovedCount -gt 0) {
        $NewUserPath = ($FilteredEntries -join ";")
        [Environment]::SetEnvironmentVariable("PATH", $NewUserPath, "User")
        Write-Success "AyasCode dizini kullanici PATH degiskeninden cikarildi."
    } else {
        Write-Step "AyasCode zaten kullanici PATH icinde kayitli degildi."
    }
}

# Mevcut oturumun PATH degiskenini de guncelle (korunan araclari asla silme)
if ($RepoDir -and ($env:PATH -like "*$RepoDir*")) {
    $sessionPaths = $env:PATH -split ";" | Where-Object {
        try {
            $norm = [System.IO.Path]::GetFullPath($_)
            $isAyas = ($norm -eq [System.IO.Path]::GetFullPath($RepoDir))
            $hasAyasName = ($_ -like "*AyasCode*" -or $_ -like "*ayascode*")
            -not ($isAyas -and $hasAyasName)
        } catch {
            $true
        }
    }
    $env:PATH = ($sessionPaths -join ";")
}

# 3. Pip paketi kaldirimi (eger pip ile kurulduysa)
$pyCandidates = @("python", "py", "python3")
foreach ($cand in $pyCandidates) {
    $found = Get-Command $cand -ErrorAction SilentlyContinue
    if ($found) {
        try {
            $pipCheck = ""
            if ($cand -eq "py") {
                $pipCheck = (py -3 -m pip show ayascode 2>$null)
            } else {
                $pipCheck = (& $cand -m pip show ayascode 2>$null)
            }
            if ($pipCheck) {
                Write-Step "Pip ile kurulu paket bulundu; kaldiriliyor..."
                if ($cand -eq "py") {
                    py -3 -m pip uninstall -y ayascode --quiet 2>$null
                } else {
                    & $cand -m pip uninstall -y ayascode --quiet 2>$null
                }
                Write-Success "Pip 'ayascode' paketi kaldirildi."
                break
            }
        } catch {}
    }
}

# Guvenli Dizin Silme Fonksiyonu
function Safe-RemoveAyasDirectory([string]$targetPath, [string]$label) {
    if (-not $targetPath -or $targetPath.Trim() -eq "") {
        Write-WarnMsg "Gecersiz bos dizin yolu; silme atlandi ($label)."
        return
    }

    try {
        $fullPath = [System.IO.Path]::GetFullPath($targetPath)
    } catch {
        Write-WarnMsg "Dizin yolu cozumlenemedi; silme atlandi: $targetPath"
        return
    }

    # 1. Kok dizin ve ana profil korumasi
    $root = [System.IO.Path]::GetPathRoot($fullPath)
    $userProfile = if ($env:USERPROFILE) { $env:USERPROFILE } else { [Environment]::GetFolderPath("UserProfile") }
    if ($fullPath -eq $root -or ($userProfile -and $fullPath -eq [System.IO.Path]::GetFullPath($userProfile)) -or ($env:LOCALAPPDATA -and $fullPath -eq [System.IO.Path]::GetFullPath($env:LOCALAPPDATA))) {
        Write-FailMsg "Kritik Guvenlik Engeli: Kok veya ana sistem/profil dizini silinemez: $fullPath"
        return
    }

    # 2. Antigravity ve diger gelistirici araclari kara listesi
    $norm = $fullPath.ToLower()
    $blacklisted = @("antigravity", "agy", ".gemini", ".claude", ".cursor", "windows", "system32", "program files")
    foreach ($bad in $blacklisted) {
        if ($norm -like "*\$bad*" -or $norm -like "*\$bad" -or $norm -like "*/$bad*" -or $norm -like "*/$bad") {
            Write-FailMsg "Kritik Guvenlik Engeli: Korunan arac/dizin tespit edildi ($bad), silme engellendi: $fullPath"
            return
        }
    }

    # 3. Yalnizca adinda AyasCode veya .ayascode olan dizinler silinebilir
    $leaf = Split-Path -Leaf $fullPath
    if ($leaf -ne "AyasCode" -and $leaf -ne ".ayascode") {
        Write-FailMsg "Kritik Guvenlik Engeli: Yalnizca AyasCode dizinleri silinebilir. Hedef: $fullPath"
        return
    }

    if (Test-Path $fullPath) {
        Remove-Item -Path $fullPath -Recurse -Force -ErrorAction Stop
        Write-Success "$label silindi: $fullPath"
    }
}

# 4. Yapilandirma ve Veri Temizligi Karari
$AppDataDir = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "AyasCode" } else { $null }
$userProfileDir = if ($env:USERPROFILE) { $env:USERPROFILE } else { [Environment]::GetFolderPath("UserProfile") }
$HomeDataDir = if ($userProfileDir) { Join-Path $userProfileDir ".ayascode" } else { $null }
$WorkspaceBackups = if ($RepoDir) { Join-Path $RepoDir ".ayascode" } else { $null }

$ShouldDeleteConfig = $false

if ($Wipe) {
    $ShouldDeleteConfig = $true
} elseif ($KeepConfig) {
    $ShouldDeleteConfig = $false
} else {
    $isInteractive = [Environment]::UserInteractive
    if ($Force -or (-not $isInteractive)) {
        $ShouldDeleteConfig = $false
        Write-Step "Etkilesimsiz mod: Yapilandirma ve API anahtarlari korundu (tam silme icin -Wipe kullanin)."
    } else {
        Write-Host ""
        $answer = Read-Host "Kayitli API anahtarlarinizi ve AyasCode ayarlarinizi da silmek istiyor musunuz? [e/H]"
        if ($answer -match "^(e|evet|y|yes)$") {
            $ShouldDeleteConfig = $true
        } else {
            $ShouldDeleteConfig = $false
        }
    }
}

if ($ShouldDeleteConfig) {
    Write-Step "Yapilandirma ve yedek dosyalari siliniyor (-Wipe)..."
    if ($AppDataDir) {
        Safe-RemoveAyasDirectory -targetPath $AppDataDir -label "Uygulama verileri"
    }
    if ($HomeDataDir) {
        Safe-RemoveAyasDirectory -targetPath $HomeDataDir -label "Kullanici dizini verileri"
    }
    if ($WorkspaceBackups) {
        Safe-RemoveAyasDirectory -targetPath $WorkspaceBackups -label "Proje yedek dizini"
    }
} else {
    Write-Step "Kayitli yapilandirma ve API anahtarlari korundu."
    if (Test-Path $AppDataDir) {
        Write-Host "  Yapilandirma konumu: $AppDataDir\config.json" -ForegroundColor Gray
    }
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "            AyasCode Kaldirma Tamamlandi!                 " -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "- Terminal PATH baglantisi temizlendi." -ForegroundColor White
Write-Host "  (NOT: PATH degisikliginin gecerli olmasi icin terminalinizi kapatip yenisini acin)" -ForegroundColor Gray
if ($ShouldDeleteConfig) {
    Write-Host "- Tum API anahtarlari ve yapilandirma sifirlandi." -ForegroundColor White
} else {
    Write-Host "- Yeniden kurmak isterseniz anahtarlariniz hazir bekliyor." -ForegroundColor White
}
Write-Host "- Tekrar kurmak icin: powershell -ExecutionPolicy Bypass -File scripts\install.ps1" -ForegroundColor Gray
Write-Host "==========================================================" -ForegroundColor Green
Write-Host ""
