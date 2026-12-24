param(
    [string]$InstallDir = "$env:ProgramFiles\Okul Zili",
    # Yalnız ses kartı olmayan derleme makinesi (GitHub) için; okulda kullanılmaz.
    [switch]$SesCihaziYok
)

$ErrorActionPreference = "Stop"
$failures = [System.Collections.Generic.List[string]]::new()
$executable = Join-Path $InstallDir "OkulZili.exe"

if (-not (Test-Path -LiteralPath $executable)) {
    $failures.Add("Uygulama bulunamadı: $executable")
} else {
    foreach ($relativePath in @(
        "_internal\_tkinter.pyd",
        "_internal\tcl86t.dll",
        "_internal\tk86t.dll",
        "_internal\_tcl_data\init.tcl",
        "_internal\_tk_data\tk.tcl"
    )) {
        $requiredPath = Join-Path $InstallDir $relativePath
        if (-not (Test-Path -LiteralPath $requiredPath)) {
            $failures.Add("Tk arayüz bileşeni eksik: $relativePath")
        }
    }
    foreach ($argument in @("--paket-kontrol", "--tepsi-kontrol", "--ilk-kurulum-kontrol", "--istisna-kontrol", "--sinav-kontrol", "--baslangic-kontrol", "--giris-penceresi-kontrol", "--arayuz-kontrol", "--gozetimsiz-kontrol", "--ses-cihazi-kontrol", "--panel-kontrol")) {
        if ($SesCihaziYok -and $argument -eq "--ses-cihazi-kontrol") {
            Write-Output "ATLANDI: $argument (ses kartı yok)"
            continue
        }
        $process = Start-Process -FilePath $executable -ArgumentList $argument -PassThru -WindowStyle Hidden
        if (-not $process.WaitForExit(10000)) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            $failures.Add("$argument kontrolü 10 saniyede tamamlanmadı (zaman aşımı).")
            continue
        }
        if ($process.ExitCode -ne 0) {
            $failures.Add("$argument kontrolü başarısız: $($process.ExitCode)")
        }
    }
}

try {
    $task = Get-ScheduledTask -TaskName "Okul Zili"
    if (-not ($task.Triggers | Where-Object { $_.CimClass.CimClassName -eq "MSFT_TaskLogonTrigger" })) {
        $failures.Add("Görev Zamanlayıcı oturum açma tetikleyicisi yok.")
    }
    if ($task.Settings.DisallowStartIfOnBatteries) {
        $failures.Add("Görev yalnızca AC güçte başlayacak biçimde ayarlanmış.")
    }
    if ($task.Settings.StopIfGoingOnBatteries) {
        $failures.Add("Görev bataryaya geçince duracak biçimde ayarlanmış.")
    }
    if ($task.Settings.RestartCount -lt 5) {
        $failures.Add("Görev beklenmeyen kapanma sonrasında yeterli sayıda yeniden başlatılmayacak.")
    }
} catch {
    $failures.Add("Görev Zamanlayıcı görevi okunamadı: $($_.Exception.Message)")
}

if ($failures.Count -gt 0) {
    $failures | ForEach-Object { Write-Output "BAŞARISIZ: $_" }
    exit 1
}

$audioText = if ($SesCihaziYok) { "" } else { " ve ses cihazı" }
Write-Output "BAŞARILI: Windows kurulum, otomatik başlatma, başlangıç penceresi, tepsi, arayüz, yerel panel$audioText kontrolleri geçti."
exit 0
