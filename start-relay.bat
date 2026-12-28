@echo off
setlocal enabledelayedexpansion

:: Ensure running as Administrator
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Requesting Administrator privileges...
    powershell -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)

echo [1/4] Starting Docker & containers inside WSL...
wsl -u root service docker start >nul 2>&1
wsl bash -c "cd /mnt/c/Users/rg/Downloads/revive-cdn/cdn && docker compose up -d"

echo [2/4] Detecting current WSL2 IP...
for /f "tokens=1" %%i in ('wsl hostname -I') do set WSL_IP=%%i
echo       WSL2 IP is %WSL_IP%

echo [3/4] Updating TCP port forwarding (192.168.1.253 -^> %WSL_IP%)...
for %%p in (53 80 443 9500 9600 9700) do (
    netsh interface portproxy delete v4tov4 listenport=%%p listenaddress=192.168.1.253 >nul 2>&1
    netsh interface portproxy add v4tov4 listenport=%%p listenaddress=192.168.1.253 connectport=%%p connectaddress=%WSL_IP% >nul
)

echo [4/4] Starting UDP DNS Relay (192.168.1.253:53 -^> %WSL_IP%:53)...
echo Keep this window open while your devices are connected. Press Ctrl+C to stop.
python3 -c "import socket,threading; w='%WSL_IP%'; s=socket.socket(2,2); s.bind(('192.168.1.253',53)); print('Relay active!'); [threading.Thread(target=lambda d,a:(c:=socket.socket(2,2),c.settimeout(3),c.sendto(d,(w,53)),s.sendto(c.recv(4096),a)),args=s.recvfrom(4096),daemon=True).start() for _ in iter(int,1)]"
pause
