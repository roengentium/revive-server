#!/usr/bin/env python3
import plistlib, re, sys, zipfile

if len(sys.argv) != 4:
    sys.exit(__doc__)
src, out, base = sys.argv[1], sys.argv[2], sys.argv[3].rstrip("/")
if not re.fullmatch(r"http://[0-9A-Za-z.-]+:\d+", base):
    sys.exit("server address must look like http://192.168.1.253:9500")
host = base[len("http://"):]


def swap(data, old, new):
    if old not in data:
        sys.exit(f"{old!r} not found: wrong app version, or already patched")
    return data.replace(old, new)


def patch_js(d):
    d = swap(d, b'"//discordapp.com/api"', f'"//{host}/api"'.encode())
    d = swap(d, b"https://discordapp.com", base.encode())
    d = swap(d, b"https://cdn.discordapp.com", base.encode())
    # voice: the app builds wss://, the server speaks ws://
    return swap(d, b'g = /^https/.test(location.protocol) ? "wss:" : "ws:"', b'g = "ws:"')


def patch_binary(d):
    # stop the app replacing our JavaScript with a download from Discord (same length on purpose)
    return swap(d, b"https://dl.discordapp.net/apps/ios/", b"https://localhost.invalid/apps/ios/")


def patch_plist(d):
    p = plistlib.loads(d)
    p["NSAppTransportSecurity"] = {"NSAllowsArbitraryLoads": True}  # plain HTTP to your LAN
    p["CFBundleDisplayName"] = "Revive Chat"
    return plistlib.dumps(p, fmt=plistlib.FMT_BINARY)


done = set()
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
    for info in zin.infolist():
        parts = info.filename.split("/")
        inside = "/".join(parts[2:]) if len(parts) > 2 and parts[0] == "Payload" else None
        # old signature and app extensions would only make re-signing fail
        if inside and (parts[2] in ("_CodeSignature", "PlugIns", "Watch") or parts[-1] == "embedded.mobileprovision"):
            continue
        data = zin.read(info)
        if inside == "Discord":  # some dumped IPAs lose the executable bit
            info.create_system, info.external_attr = 3, 0o100755 << 16
        fn = {"main.jsbundle": patch_js, "Discord": patch_binary, "Info.plist": patch_plist}.get(inside)
        if fn:
            data = fn(data)
            done.add(inside)
        zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)  # keeps Unix permissions
if len(done) != 3:
    sys.exit("this does not look like the Discord IPA")
print(f"done -> {out}")
