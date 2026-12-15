# Build USB Doctor as a single EXE and copy it to D:\Py Tools
Set-Location $PSScriptRoot
python -m PyInstaller --noconfirm --onefile --windowed --log-level WARN --name USBDoctor `
    --distpath dist --workpath build --specpath build usb_doctor.py
if ($LASTEXITCODE -ne 0) { Write-Host "Build failed"; exit 1 }
Copy-Item dist\USBDoctor.exe ..\USBDoctor.exe -Force
Write-Host "Done: $((Resolve-Path ..\USBDoctor.exe).Path)"
