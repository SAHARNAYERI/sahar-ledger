$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

if (-not (Test-Path ".venv-release")) {
    py -3.12 -m venv .venv-release
}

$Python = Join-Path $ProjectRoot ".venv-release\Scripts\python.exe"
& $Python -m pip install --upgrade pip
& $Python -m pip install -e ".[dev,release]"
& $Python -m pytest
& $Python -m ruff check src tests migrations packaging
& $Python -m black --check src tests migrations packaging
& $Python -m PyInstaller packaging\qma-moneyguard.spec --noconfirm --clean

$SelfTestDir = Join-Path $env:TEMP ("qma-moneyguard-self-test-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $SelfTestDir | Out-Null
try {
    $env:QMA_DATA_DIR = $SelfTestDir
    & ".\dist\QMA-MoneyGuard.exe" --self-test
    if ($LASTEXITCODE -ne 0) {
        throw "Frozen executable self-test failed with exit code $LASTEXITCODE"
    }
    $SelfTestResult = Get-Content (Join-Path $SelfTestDir "self-test.json") -Raw |
        ConvertFrom-Json
    if (
        $SelfTestResult.database -ne "ok" -or
        $SelfTestResult.ocr -ne "ok" -or
        $SelfTestResult.spreadsheet -ne "ok" -or
        $SelfTestResult.assets -ne "ok"
    ) {
        throw "Frozen executable database/OCR/Excel/assets self-test failed"
    }
}
finally {
    Remove-Item Env:\QMA_DATA_DIR -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $SelfTestDir -Recurse -Force -ErrorAction SilentlyContinue
}

$IsccCandidates = @(
    $env:QMA_ISCC,
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)
$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) {
    throw "Inno Setup 6 is required. Install it from https://jrsoftware.org/isinfo.php"
}

& $Iscc "packaging\windows-installer.iss"
$Installer = Join-Path $ProjectRoot "outputs\windows\QMA-MoneyGuard-1.5.0-Setup.exe"
if (-not (Test-Path $Installer)) {
    throw "Installer was not created."
}

$Hash = (Get-FileHash $Installer -Algorithm SHA256).Hash.ToLowerInvariant()
"$Hash  QMA-MoneyGuard-1.5.0-Setup.exe" |
    Set-Content "outputs\windows\SHA256SUMS.txt" -Encoding ascii
Write-Host "Release ready: $Installer"
Write-Host "SHA-256: $Hash"
