# Patched Vine 5.14.0

The stock APK pins `api.vineapp.com` and `media.vineapp.com` to old VeriSign/GeoTrust/DigiCert root keys
(`co.vine.android.network.ssl.VinePins`), so a custom CA alone is rejected. `patched/vine-5.14.0-private.apk`
swaps one dead pin (VERISIGN_CLASS1) for the SHA-1 of *our* CA's public key, and is re-signed with our own key.
Nothing else in the app is modified. Other hosts (config.vineapp.com etc.) are not pinned; they only need CA trust.

## 1. Certs (already generated; re-run only after deleting certs/*)
    bash certs/gen_certs.sh        # ca.pem/ca.der, leaf.pem/leaf.key, ca.pin, apk.key/apk.pem
Keep `*.key` private. Caddy serves `leaf.pem` for the vineapp hosts (see Caddyfile).

## 2. Re-patch (e.g. different APK build or CA)
    python3 tools/patch_vine_apk.py original.apk patched/out.apk certs/ca.pin certs/apk.key certs/apk.pem
Add `--digest sha1` for Android 4.1-4.2 (pre-API 18) devices. Exits with an error if the pin string isn't found.

## 3. Install on the device
1. Install the CA: copy `certs/ca.der` to the phone, Settings > Security > Install a certificate > CA certificate.
   (The app targets API 22, so Android trusts user-installed CAs for it.)
2. Uninstall the original Vine first (the signature differs), then:
       adb install vine-5.14.0-private.apk
   Android 14+ refuses apps targeting API < 23; use:
       adb install --bypass-low-target-sdk-block vine-5.14.0-private.apk
3. The APK only ships 32-bit ARM libs (armeabi-v7a). Use a device/emulator that still runs 32-bit ARM apps;
   many recent phones and Apple-silicon emulators cannot.
4. Point the phone's DNS at the gateway machine (dnsmasq) and launch the app.
