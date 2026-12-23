# 新叶助手-交子不烧心 · Windows 一键精简打包脚本（默认管理员权限 + 新叶喵图标）
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venvDir = Join-Path $PSScriptRoot ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"

if (-not (Test-Path $venvPy)) {
    Write-Host "[1/4] 创建全新轻量虚拟环境..." -ForegroundColor Green
    python -m venv $venvDir
}

Write-Host "[2/4] 安装精简依赖 (仅 numpy + Pillow + pyinstaller)..." -ForegroundColor Green
& $venvPy -m pip install -q --upgrade pip
& $venvPy -m pip install -q -r requirements.txt pyinstaller

Write-Host "[3/4] 打包单文件「新叶助手-交子不烧心.exe」(默认管理员权限)..." -ForegroundColor Green
& $venvPy -m PyInstaller --noconfirm --clean "新叶助手-交子不烧心.spec"

Write-Host "[4/4] 同步使用说明并清理临时构建缓存..." -ForegroundColor Green
$buildDir = Join-Path $PSScriptRoot "build"
if (Test-Path $buildDir) {
    Remove-Item $buildDir -Recurse -Force
}

$manual = Join-Path $PSScriptRoot "使用说明.txt"
if (Test-Path $manual) {
    Copy-Item $manual (Join-Path $PSScriptRoot "dist\使用说明.txt") -Force
}

$exe = Join-Path $PSScriptRoot "dist\新叶助手-交子不烧心.exe"
if (Test-Path $exe) {
    $mb = [math]::Round((Get-Item $exe).Length / 1MB, 2)
    Write-Host ""
    Write-Host "打包完成! 输出路径: $exe ($mb MB)" -ForegroundColor Cyan
} else {
    throw "未找到输出文件: $exe"
}
