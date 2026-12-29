# revive-server

Self-hosted backend stack for older mobile apps.

## Setup

```bash
./setup.sh <YOUR_LAN_IP>
docker compose up -d --build
docker compose logs -f
```

For DNS-based apps, set your phone's Wi-Fi DNS to your server's IP and install `certs/ca.der` as a trusted CA.

## Supported Apps

| App | Connection | Status |
|---|---|---|
| Vine | DNS + CA + patched APK | Working (adapter + media CDN) |
| musical.ly, TikTok, Instagram | DNS + CA | Working (adapters) |
| Snapchat, Yik Yak | DNS + CA | Not Working, experimental |
| Discord | Patched app | Works |
| Amino | Patched app | Works |
| Twitter | Patched app | Untested on device |

## Admin

```bash
docker compose exec twitter python twitter_server.py adduser NAME you@example.com PASSWORD
docker compose exec discord python revive_server.py addbot BOTNAME "Revived"
```

