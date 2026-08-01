$ErrorActionPreference = 'Stop'

try {
    $response = Invoke-RestMethod -Uri 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 5
    $tunnel = $response.tunnels |
        Where-Object { $_.config.addr -match '8001' -and $_.proto -eq 'https' } |
        Select-Object -First 1

    if ($null -ne $tunnel) {
        Write-Host ''
        Write-Host 'SePay webhook:' -ForegroundColor Cyan
        Write-Host ($tunnel.public_url + '/webhook/sepay-taikhoan') -ForegroundColor Green
        exit 0
    }

    Write-Host 'Khong tim thay tunnel ngrok HTTPS cho port 8001.' -ForegroundColor Yellow
    exit 2
}
catch {
    Write-Host 'Chua ket noi duoc ngrok API tai http://127.0.0.1:4040.' -ForegroundColor Yellow
    Write-Host 'Hay doi vai giay roi chay SHOW_WEBHOOK_URL.bat.' -ForegroundColor Yellow
    exit 1
}
