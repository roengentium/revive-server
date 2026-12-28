#!/usr/bin/env python3
"""Repoint Twitter iOS 6.50 (decrypted IPA) at your own twitter_server.py. Standard library only.
usage: python patch_twitter_ipa.py Twitter_6_50.ipa twitter-revive.ipa 192.168.1.253
Give the IP only: the app's built-in addresses are too short for a port, so the server also listens on 80.
The output is NOT signed."""
import plistlib, re, struct, sys, zipfile

if len(sys.argv) != 4:
    sys.exit(__doc__)
src, out, ip = sys.argv[1:]
if not re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}", ip):
    sys.exit("give just the IP address, like 192.168.1.253")
NAMES = ("api", "upload", "mobile")


def new_text(old):
    for name in NAMES:
        host = f"{name}.twitter.com".encode()
        if old == host:
            return ip.encode()
        if old.startswith(b"https://" + host):
            return b"http://" + ip.encode() + old[len(b"https://" + host):]
    return None


def patch_slice(d, base):
    magic = struct.unpack_from("<I", d, base)[0]
    wide = magic == 0xfeedfacf
    if magic not in (0xfeedface, 0xfeedfacf):
        sys.exit("unexpected program format")
    q, sections = base + (32 if wide else 28), {}
    for _ in range(struct.unpack_from("<I", d, base + 16)[0]):
        cmd, size = struct.unpack_from("<II", d, q)
        if cmd == (0x19 if wide else 1):  # segment: collect its sections
            head, step = (72, 80) if wide else (56, 68)
            for k in range(struct.unpack_from("<I", d, q + (64 if wide else 48))[0]):
                s = q + head + step * k
                sections[bytes(d[s:s + 16]).rstrip(b"\0")] = struct.unpack_from("<QQI" if wide else "<III", d, s + 32)
        q += size
    caddr, csize, coff = sections[b"__cstring"]
    _, fsize, foff = sections[b"__cfstring"]
    rec_size, fmt, length_fmt = (32, "<QQ", "<Q") if wide else (16, "<II", "<I")
    done = {}
    for rec in range(base + foff, base + foff + fsize, rec_size):  # NSString constants
        ptr, length = struct.unpack_from(fmt, d, rec + rec_size // 2)
        if not caddr <= ptr < caddr + csize:
            continue
        at = base + coff + ptr - caddr
        if at not in done:
            old = bytes(d[at:at + length])
            new = new_text(old)
            if new is None:
                continue
            assert len(new) <= len(old)
            d[at:at + len(old)] = new.ljust(len(old), b"\0")
            done[at] = len(new)
        struct.pack_into(length_fmt, d, rec + rec_size * 3 // 4, done[at])
    return len(done)


def patch_binary(data):
    d = bytearray(data)
    bases = [0]
    if d[:4] == b"\xca\xfe\xba\xbe":
        bases = [struct.unpack_from(">I", d, 16 + 20 * i)[0] for i in range(struct.unpack_from(">I", d, 4)[0])]
    for base in bases:
        n = patch_slice(d, base)
        if not n:
            sys.exit("server addresses not found: wrong app, or already patched")
        print(f"changed {n} addresses")
    return bytes(d)


found = False
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
    for info in zin.infolist():
        parts = info.filename.split("/")
        inside = "/".join(parts[2:]) if len(parts) > 2 and parts[0] == "Payload" else None
        if inside and (parts[2] in ("_CodeSignature", "PlugIns", "Watch") or parts[-1] == "embedded.mobileprovision"):
            continue
        data = zin.read(info)
        if inside == "Twitter":
            data, found = patch_binary(data), True
            info.create_system, info.external_attr = 3, 0o100755 << 16
        elif inside == "Info.plist":
            p = plistlib.loads(data)
            p["CFBundleDisplayName"] = "Revive Bird"
            p["NSAppTransportSecurity"] = {"NSAllowsArbitraryLoads": True}
            data = plistlib.dumps(p, fmt=plistlib.FMT_BINARY)
        zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
if not found:
    sys.exit("this is not the Twitter IPA")
print(f"done -> {out}")
