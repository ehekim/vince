# Vince.exe derle + ikonu üret + masaüstündeki Vince klasörünü ayarları koruyarak güncelle
param([switch]$DeployOnly)

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot

if (-not $DeployOnly) {
    $py = ".\.venv\Scripts\python.exe"
    if (-not (Test-Path $py)) {
        Write-Host "📦 Sanal ortam (.venv) ve bağımlılıklar kuruluyor (tek seferlik)..." -ForegroundColor Yellow
        python -m venv .venv
        $py = ".\.venv\Scripts\python.exe"
        & $py -m pip install --upgrade pip -q
        if (Test-Path "requirements.lock.txt") {
            & $py -m pip install -r requirements.lock.txt
        } else {
            & $py -m pip install -r requirements.txt pyinstaller pytest pytest-asyncio
        }
    } else {
        & $py -c "import PyInstaller, webview, pypdf, cv2" 2>$null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "⬇️ Eksik paketler kuruluyor..." -ForegroundColor Yellow
            & $py -m pip install -r requirements.txt pyinstaller pytest pytest-asyncio
        }
    }

    Write-Host "🎨 Özel nokta-matris ikon üretiliyor..." -ForegroundColor Cyan
    & $py -c "import PIL" 2>$null
    if ($LASTEXITCODE -ne 0) { & $py -m pip install -q pillow }
    & $py generate_icon.py

    Write-Host "🔨 Vince.exe derleniyor..." -ForegroundColor Cyan
    & $py -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --onedir `
        --name "Vince" `
        --icon "vince\ui\vince.ico" `
        --add-data "vince\ui\index.html;vince\ui" `
        --add-data "vince\ui\vince.ico;vince\ui" `
        --add-data "vince\ui\icon_source.jpg;vince\ui" `
        --collect-binaries "sounddevice" `
        --collect-binaries "_sounddevice_data" `
        --collect-all "webview" `
        --collect-data "certifi" `
        --hidden-import "vince.audio.levels" `
        --hidden-import "vince.audio.vad" `
        --hidden-import "vince.audio.stt" `
        --hidden-import "vince.audio.wakeword" `
        --hidden-import "vince.audio.gestures" `
        --hidden-import "vince.ui.tray" `
        --hidden-import "vince.tools.desktop_agent" `
        --hidden-import "vince.tools.spotify" `
        --hidden-import "vince.tools.pc" `
        --hidden-import "vince.tools.internet" `
        --hidden-import "vince.tools.hardware" `
        --hidden-import "vince.tools.productivity" `
        --hidden-import "vince.tools.routines" `
        --hidden-import "vince.tools.documents" `
        --hidden-import "vince.tools.email_reader" `
        --hidden-import "vince.tools.vision" `
        --hidden-import "vince.tools.face_vision" `
        --hidden-import "vince.tools.embodiment" `
        --hidden-import "vince.tools.usb_cam" `
        --hidden-import "vince.tools.updater" `
        --hidden-import "vince.tools.wellness" `
        --hidden-import "cv2" `
        --hidden-import "pypdf" `
        --hidden-import "serial.tools.list_ports" `
        --hidden-import "PIL.ImageGrab" `
        --exclude-module "torch" `
        --exclude-module "torchaudio" `
        --exclude-module "torchvision" `
        --exclude-module "faster_whisper" `
        --exclude-module "ctranslate2" `
        --exclude-module "onnxruntime" `
        --exclude-module "av" `
        --exclude-module "matplotlib" `
        --exclude-module "scipy" `
        --exclude-module "pytest" `
        --exclude-module "tkinter" `
        run_app.py
}

if (-not (Test-Path "dist\Vince\Vince.exe")) {
    throw "PyInstaller derlemesi başarısız oldu, dist\Vince\Vince.exe oluşturulamadı."
}

# Açık Vince.exe varsa kapat ki DLL/DB dosyaları kilitli kalmasın
Write-Host "⏹️ Açık Vince.exe varsa kapatılıyor..." -ForegroundColor Yellow
Stop-Process -Name "Vince" -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 1000
if (Get-Process -Name "Vince" -ErrorAction SilentlyContinue) {
    throw "Açık olan Vince.exe kapatılamadı (yönetici haklarıyla çalışıyor olabilir). Lütfen sistem tepsisinden Vince'i kapatıp tekrar deneyin."
}

# Masaüstündeki Vince klasörünü .env / karakter / hafıza / data korunarak güncelle
$desktopDir = [Environment]::GetFolderPath("Desktop")
if (-not $desktopDir) { $desktopDir = Join-Path $env:USERPROFILE "Desktop" }
$docsDir = [Environment]::GetFolderPath("MyDocuments")
if (-not $docsDir) { $docsDir = Join-Path $env:USERPROFILE "Documents" }

$dest = Join-Path $desktopDir "Vince"
$lnkPath = Join-Path $desktopDir "Vince.lnk"
$yedekRoot = Join-Path $docsDir "Vince_Yedek"
$appBak = Join-Path $yedekRoot "Vince_Uygulama"
$bak = "$env:TEMP\vince_deploy_bak"
$srcData = if (Test-Path $dest) { $dest } else { $null }

if ($srcData) {
    if (Test-Path $bak) { Remove-Item $bak -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $bak | Out-Null
    foreach ($f in @(".env","config.yaml","karakter.txt","hafiza.txt")) {
        if (Test-Path "$srcData\$f") { Copy-Item "$srcData\$f" "$bak\$f" -Force }
    }
    if (Test-Path "$srcData\data") {
        New-Item -ItemType Directory -Force -Path "$bak\data" | Out-Null
        Get-ChildItem "$srcData\data" -Force | Copy-Item -Destination "$bak\data" -Recurse -Force
    }
}

if (Test-Path $dest) {
    Remove-Item $dest -Recurse -Force -ErrorAction Stop
}

New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item "dist\Vince\*" $dest -Recurse -Force
Copy-Item "config.yaml" "$dest\config.yaml" -Force
Copy-Item ".env.example" "$dest\.env.example" -Force

if (Test-Path $bak) {
    foreach ($f in @(".env","config.yaml","karakter.txt","hafiza.txt")) {
        if (Test-Path "$bak\$f") { Copy-Item "$bak\$f" "$dest\$f" -Force }
    }
    if (Test-Path "$bak\data") {
        New-Item -ItemType Directory -Force -Path "$dest\data" | Out-Null
        Get-ChildItem "$bak\data" -Force | ForEach-Object {
            if ($_.Name -eq "data") {
                Get-ChildItem $_.FullName -Force | Copy-Item -Destination "$dest\data" -Recurse -Force
            } else {
                Copy-Item $_.FullName -Destination "$dest\data" -Recurse -Force
            }
        }
        if ((Test-Path "$dest\data\.spotify_cache") -and -not (Test-Path "$dest\data\spotify_cache.json")) {
            Copy-Item "$dest\data\.spotify_cache" "$dest\data\spotify_cache.json" -Force
        }
        if (Test-Path "$dest\data\data\.spotify_cache") {
            if (-not (Test-Path "$dest\data\spotify_cache.json")) {
                Copy-Item "$dest\data\data\.spotify_cache" "$dest\data\spotify_cache.json" -Force
            }
            Remove-Item "$dest\data\data" -Recurse -Force -ErrorAction SilentlyContinue
        }
        # Eski veritabanı ve log dosya adlarını veri kaybetmeden vince.* adlarına taşı
        if ((Test-Path "$dest\data\moruk.db") -and -not (Test-Path "$dest\data\vince.db")) {
            Move-Item "$dest\data\moruk.db" "$dest\data\vince.db" -Force
            foreach ($ext in @("-wal", "-shm")) {
                if ((Test-Path "$dest\data\moruk.db$ext") -and -not (Test-Path "$dest\data\vince.db$ext")) {
                    Move-Item "$dest\data\moruk.db$ext" "$dest\data\vince.db$ext" -Force
                }
            }
        }
        Remove-Item "$dest\data\moruk.db*" -Force -ErrorAction SilentlyContinue
        if ((Test-Path "$dest\data\moruk.log") -and -not (Test-Path "$dest\data\vince.log")) {
            Move-Item "$dest\data\moruk.log" "$dest\data\vince.log" -Force
        }
        Remove-Item "$dest\data\moruk.log*" -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path "$dest\config.yaml") {
        $cfgRaw = Get-Content "$dest\config.yaml" -Raw -Encoding UTF8
        $cfgNew = $cfgRaw -replace 'data/moruk\.log', 'data/vince.log' -replace 'jarvis_voice:', 'work_voice:'
        if ($cfgNew -ne $cfgRaw) {
            [System.IO.File]::WriteAllText("$dest\config.yaml", $cfgNew, (New-Object System.Text.UTF8Encoding($false)))
        }
    }
    Remove-Item $bak -Recurse -Force -ErrorAction SilentlyContinue
}

ie4uinit.exe -show 2>$null

# Masaüstü kısayolunu Vince.exe'ye güncelle
try {
    $sh = New-Object -ComObject WScript.Shell
    $lnk = $sh.CreateShortcut($lnkPath)
    $lnk.TargetPath = "$dest\Vince.exe"
    $lnk.WorkingDirectory = $dest
    $lnk.IconLocation = "$dest\_internal\vince\ui\vince.ico"
    $lnk.Description = "VINCE Masaüstü Robot Asistan"
    $lnk.Save()
} catch {
    Write-Warning "Masaüstü kısayolu güncellenemedi: $_"
}

# Belgeler içindeki hazır uygulama yedeğini (Vince_Uygulama) güncel tut
if (Test-Path $yedekRoot) {
    if (Test-Path $appBak) { Remove-Item $appBak -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path $appBak | Out-Null
    Copy-Item "$dest\*" $appBak -Recurse -Force
}

Write-Host "`n✅ Vince.exe güncellendi: $dest\Vince.exe" -ForegroundColor Green
