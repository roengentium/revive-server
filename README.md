# revive-server

One Docker stack for all the revival backends.

    ./setup.sh 192.168.1.253      # your server's LAN IP
    docker compose up -d --build
    docker compose logs -f

| App | How the phone reaches it | State (from the code's own notes) |
|---|---|---|
| Vine | DNS + CA + patched APK | adapter + media CDN |
| musical.ly, Instagram 6.24 | DNS + CA | adapters |
| Snapchat, Yik Yak | DNS + CA | placeholders, log only |
| Discord | patched app, port 9500 tcp+udp | unverified on device |
| Amino | patched app, port 9600 | unverified on device |
| Twitter | patched app, 9700 (Android) or 80 (iOS) | unverified on device |

DNS-based apps: set the phone's Wi-Fi DNS to the server and install `certs/ca.der`.

## Addresses baked into the patched apps
- 192.168.1.253: Discord (both), Twitter (both; the iOS one was re-patched), Amino iOS.
- **Amino APK still points at 192.168.1.147.** Re-patch it:
  `python3 patchers/patch_amino_apk.py clients/amino/amino.apk clients/amino/amino-revive.apk http://192.168.1.253:9600`
  (run from `clients/amino` with full paths if you want it to reuse that folder's `revive.keystore`).
- IPAs are unsigned after patching; sign them before installing.
- If your server has a different IP, re-patch all of them.

## Admin
    docker compose exec twitter python twitter_server.py adduser NAME you@x.test PASSWORD
    docker compose exec discord python revive_server.py addbot BOTNAME "Revived"

## Keep private
`.env`, `certs/*.key`, `clients/`, `data/` (accounts), and `unmatched.log` files, which can hold
passwords and session tokens. Keep the server on your LAN only.
