# Revive server: quick start (Vine 5.14.0)

One stack: DNS (dnsmasq) -> gateway (Caddy, static TLS) -> Vine API adapter + media CDN.

    cdn/
      docker-compose.yml     dns + caddy + vine-adapter + cdn
      Caddyfile              host routing (api/config -> adapter, media -> cdn)
      dnsmasq/dnsmasq.conf   EDIT: replace 192.168.1.50 with this machine's LAN IP
      app.py, profiles.yaml  media CDN (content-addressed storage, ranges, ffmpeg thumbs, Vine PUT uploads)
      adapters/vine/         Vine API adapter (login, clientflags, timelines, posts, likes, comments)
      certs/                 private CA + leaf cert + pin (gen_certs.sh); ca.der goes on the phone
      tools/patch_vine_apk.py  patches the original APK's cert pin (see PATCHING.md)

## Run
    1. edit dnsmasq/dnsmasq.conf (LAN IP)
    2. export INTERNAL_TOKEN=something-real
    3. docker compose up --build
    4. phone: Wi-Fi DNS -> this machine; install certs/ca.der; install the patched APK (PATCHING.md)

## Where to look when something fails
    docker compose logs -f caddy dns          hosts the app asked for
    docker compose exec vine-adapter sh -c 'tail -f /data/unmatched.log'   endpoints we haven't implemented
    CDN request log: /data/requests.log inside the cdn container

## Known gaps
Like/comment response bodies are guesses; rtc websocket and s3 status.json are unmapped;
media PUT has no auth; the first login auto-creates the account (dev convenience).
Other docs: README.md (CDN), GATEWAY.md, PATCHING.md.
