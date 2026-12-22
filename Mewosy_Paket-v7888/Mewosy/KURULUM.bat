@echo off
chcp 65001 >nul
title MEWOSY OTOMATIK KURULUM
echo ============================================
echo        MEWOSY OTOMATIK KURULUM ARACI
echo ============================================
echo.

:: 1. Python kontrolu
where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [HATA] Python kurulu degil!
    echo Lutfen python.org adresinden Python indirip kurarken
    echo "Add Python to PATH" secenegini isaretleyin.
    pause
    exit /b 1
)

echo [1/4] Python bulundu. pip guncelleniyor...
python -m pip install --upgrade pip

echo [2/4] Eksik kutuphaneler yukleniyor (edge-tts, opencv-python, numpy, pyinstaller)...
python -m pip install edge-tts opencv-python numpy pyinstaller
if %errorlevel% neq 0 (
    echo [HATA] Kutuphaneler yuklenirken sorun olustu.
    pause
    exit /b 1
)

echo [3/4] Mewosy.exe derleniyor (bu islem 1-2 dakika surebilir)...
python -m PyInstaller --noconfirm --onefile --windowed --name Mewosy mewosy.py
if %errorlevel% neq 0 (
    echo [HATA] EXE derleme basarisiz oldu.
    pause
    exit /b 1
)

echo [4/4] config.json ve plugins klasoru dist icine kopyalaniyor...
if exist config.json copy /Y config.json dist\config.json >nul
if exist plugins xcopy /E /I /Y plugins dist\plugins >nul

echo.
echo ============================================
echo  KURULUM TAMAMLANDI!
echo  dist\Mewosy.exe dosyasini acabilirsiniz.
echo ============================================
pause
