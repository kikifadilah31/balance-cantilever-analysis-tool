@echo off
setlocal enabledelayedexpansion

:: ============================================================
::  bcat - wizard pemasangan dan peluncur aplikasi
::  Tidak butuh git atau Python. Setelah terpasang, aplikasi
::  berjalan lokal di PC ini.
:: ============================================================
set "REPO=https://github.com/kikifadilah31/balance-cantilever-analysis-tool"
set "ZIP_MAIN=%REPO%/archive/refs/heads/main.zip"

echo ============================================
echo   BCAT - Balance Cantilever Analysis Tool
echo ============================================
echo.

:: Folder bawaan uv, bila uv baru dipasang dan PATH belum diperbarui.
set "PATH=%PATH%;%USERPROFILE%\.local\bin"
where uv >nul 2>&1
if errorlevel 1 call :getuv
where uv >nul 2>&1
if errorlevel 1 (
    echo.
    echo [ERROR] uv belum terpasang. Pasang sendiri dari https://docs.astral.sh/uv/ ,
    echo         lalu buka lagi jendela ini.
    goto :end
)

:: Folder perintah uv, supaya bcat dikenali walau PATH belum diperbarui.
for /f "delims=" %%d in ('uv tool dir --bin 2^>nul') do set "PATH=%%d;!PATH!"

set INSTALLED=0
where bcat >nul 2>&1
if not errorlevel 1 set INSTALLED=1

if "%INSTALLED%"=="1" (
    for /f "delims=" %%v in ('bcat --version 2^>nul') do echo Terpasang: %%v
) else (
    echo Status: bcat belum terpasang di PC ini.
)
echo.
echo [1] Jalankan aplikasi (versi terpasang)
echo [2] Pasang / perbarui ke versi terbaru (butuh internet)
echo [3] Pasang versi tertentu, misal v0.5.1 (butuh internet)
echo [4] Jalankan sekali tanpa memasang (butuh internet)
echo [5] Jalankan di peramban (bila jendela aplikasi tidak muncul)
echo [6] Hapus dari PC ini
echo.
set "act=1"
set /p act="Masukkan pilihan (1-6) [Default: 1]: "

set "OPSI="
if "%act%"=="2" goto :latest
if "%act%"=="3" goto :version
if "%act%"=="4" goto :once
if "%act%"=="6" goto :remove
if "%act%"=="5" set "OPSI=--browser"
if not "%act%"=="1" if not "%act%"=="5" echo [WARN] Pilihan tidak valid, menggunakan pilihan 1.
if "%INSTALLED%"=="1" goto :run

echo.
echo bcat belum terpasang. Pasang sekarang? Butuh internet.
set "yn=Y"
set /p yn="Pasang versi terbaru (Y/N) [Default: Y]: "
if /i not "%yn%"=="Y" goto :end

:latest
call :install "%ZIP_MAIN%"
if errorlevel 1 goto :end
goto :run

:version
set "ver="
set /p ver="Masukkan versi (tag, misal v0.5.1): "
if not defined ver goto :end
call :install "%REPO%/archive/refs/tags/%ver%.zip"
if errorlevel 1 goto :end
goto :run

:once
echo.
echo Membuka bcat di jendela tersendiri. Tutup jendelanya untuk keluar.
uvx --isolated --python 3.11 --refresh-package bcat --from "bcat @ %ZIP_MAIN%" bcat
goto :end

:remove
echo.
echo Berkas proyek dan folder model MIDAS tidak ikut terhapus.
uv tool uninstall bcat
goto :end

:run
echo.
if defined OPSI (
    echo Membuka bcat di peramban. Tutup jendela ini untuk menghentikannya.
) else (
    echo Membuka bcat di jendela tersendiri. Tutup jendelanya untuk keluar.
)
bcat %OPSI%
goto :end

:: ------------------------------------------------------------
:getuv
echo uv belum terpasang di PC ini. uv adalah program gratis dari Astral yang
echo mengunduh Python dan semua paket yang dibutuhkan bcat.
echo.
set "yn=Y"
set /p yn="Pasang uv sekarang dari https://astral.sh/uv (Y/N) [Default: Y]: "
if /i not "%yn%"=="Y" exit /b 1
powershell -NoProfile -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
echo.
exit /b 0

:: ------------------------------------------------------------
:install
echo.
echo [INFO] Memasang bcat dari %~1
uv tool install --force --python 3.11 --reinstall-package bcat "bcat @ %~1"
if errorlevel 1 (
    echo [ERROR] Pemasangan gagal. Tutup bcat bila sedang terbuka, lalu periksa
    echo         koneksi internet atau nomor versinya.
    exit /b 1
)
uv tool update-shell >nul 2>&1
echo [OK] bcat terpasang.
exit /b 0

:end
echo.
pause
endlocal
