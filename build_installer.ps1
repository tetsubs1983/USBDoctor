# Build USBDoctor.exe and then the Program Files installer (dist\USBDoctor-Setup-<version>.exe)
# Requires Inno Setup 6 (https://jrsoftware.org/isinfo.php)
Set-Location $PSScriptRoot

$ver = (Select-String -Path usb_doctor.py -Pattern '^VERSION = "([^"]+)"').Matches[0].Groups[1].Value
if (-not $ver) { Write-Host "VERSION not found in usb_doctor.py"; exit 1 }

if ($args -notcontains "-SkipExe") {
    & .\build.ps1
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

$iscc = @(
    (Get-Command iscc -ErrorAction SilentlyContinue).Source,
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $iscc) { Write-Host "Inno Setup 6 (ISCC.exe) not found"; exit 1 }

& $iscc /Q "/DAppVersion=$ver" installer.iss
if ($LASTEXITCODE -ne 0) { Write-Host "Installer build failed"; exit 1 }
Write-Host "Done: $((Resolve-Path "dist\USBDoctor-Setup-$ver.exe").Path)"
