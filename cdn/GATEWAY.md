# Gateway setup

    export INTERNAL_TOKEN=something-real
    # 1. edit dnsmasq/dnsmasq.conf: your LAN IP + the real domains
    # 2. edit Caddyfile hostnames to match
    docker compose up --build

Port 53 busy on Linux (systemd-resolved)? Stop it or publish DNS on another port
and point your router/device at it appropriately.

## Make the test device use it
Set the device's Wi-Fi DNS to this machine's LAN IP (or set it in your router for a test VLAN).

## Trust the private CA
    docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./root.crt

- Android: Settings > Security > Install a certificate (CA). Apps built for API <24
  (most 2016-17 era APKs) trust user CAs. Newer-targeting apps need a patched
  network_security_config.
- iOS: AirDrop root.crt, install the profile, then Settings > General > About >
  Certificate Trust Settings > enable full trust.
- Apps with certificate pinning ignore all of this; they need a pinning bypass
  (Frida/objection or APK patching).

## Discovering domains
Point a client at the gateway and run `docker compose logs -f caddy dns`.
Unmapped hosts show up in the DNS query log and as 404s from the catch-all.
Add each one to dnsmasq.conf + Caddyfile.

## Wiring an app
1. Add its API + CDN domains to dnsmasq.conf and Caddyfile (CDN -> to_cdn).
2. Upload media with a matching host/path so the CDN alias resolves.
3. Build its adapter service and swap `import to_adapter` for a reverse_proxy.
