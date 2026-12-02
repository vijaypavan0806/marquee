# Marquee launcher: starts the local server and a Cloudflare quick tunnel, then prints the public URL.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { Write-Host "Python 3.9+ not found. Install: winget install Python.Python.3.12  (then reopen PowerShell)" -ForegroundColor Red; exit 1 }
if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) {
  Write-Host "Installing cloudflared..." -ForegroundColor Yellow
  winget install --id Cloudflare.cloudflared -e --accept-source-agreements --accept-package-agreements
  $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")
  if (-not (Get-Command cloudflared -ErrorAction SilentlyContinue)) { Write-Host "Reopen PowerShell and run .\start.ps1 again." -ForegroundColor Red; exit 1 }
}
$port = 8000
$env:PORT = "$port"
$server = Start-Process -FilePath $py.Source -ArgumentList "source_code\server.py" -PassThru -NoNewWindow
Start-Sleep 2
$log = Join-Path $env:TEMP "marquee-tunnel.log"; Remove-Item $log -ErrorAction SilentlyContinue
$tunnel = Start-Process cloudflared -ArgumentList "tunnel --url http://127.0.0.1:$port --no-autoupdate" -RedirectStandardError $log -PassThru -WindowStyle Hidden
try {
  $url = $null
  for ($i = 0; $i -lt 40 -and -not $url; $i++) {
    Start-Sleep 1
    if (Test-Path $log) { $m = Select-String -Path $log -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" | Select-Object -First 1; if ($m) { $url = $m.Matches[0].Value } }
  }
  if ($url) { Write-Host "`n  Marquee public URL:  $url`n" -ForegroundColor Green; Set-Clipboard $url } else { Write-Host "Tunnel URL not found; see $log" -ForegroundColor Red }
  Write-Host "Local: http://127.0.0.1:$port   |   Logins: data\initial_credentials.txt   |   Ctrl+C to stop"
  Wait-Process -Id $server.Id
} finally { Stop-Process -Id $tunnel.Id -ErrorAction SilentlyContinue; Stop-Process -Id $server.Id -ErrorAction SilentlyContinue }
