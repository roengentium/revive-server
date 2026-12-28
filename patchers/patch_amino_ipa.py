#!/usr/bin/env python3
"""Repoint the AltAmino 32-bit iOS build of Amino 1.8.8 at your own amino_server.py. Standard library only.
usage: python patch_amino_ipa.py original.ipa amino-revive.ipa 192.168.1.253:9600
The address may be at most 18 characters. The output is NOT signed."""
import plistlib, re, struct, sys, zipfile

if len(sys.argv) != 4:
    sys.exit(__doc__)
src, out, host = sys.argv[1], sys.argv[2], sys.argv[3].split("://")[-1].rstrip("/")
if not re.fullmatch(r"[0-9A-Za-z.-]+(:\d+)?", host) or len(host) > 18:
    sys.exit("Use IP:PORT of at most 18 characters. If yours is longer, run the server with PORT=80 "
             "and give just the IP.")


def set_strings(data, changes):
    """Edit NSString constants in a 32-bit Mach-O (thin or fat). Each new text must not be longer."""
    d = bytearray(data)
    bases = [0]
    if d[:4] == b"\xca\xfe\xba\xbe":
        bases = [struct.unpack_from(">I", d, 16 + 20 * i)[0] for i in range(struct.unpack_from(">I", d, 4)[0])]
    for base in bases:
        if struct.unpack_from("<I", d, base)[0] != 0xfeedface:
            sys.exit("expected a 32-bit app")
        q, sections = base + 28, {}
        for _ in range(struct.unpack_from("<I", d, base + 16)[0]):
            cmd, size = struct.unpack_from("<II", d, q)
            if cmd == 1:  # LC_SEGMENT
                for k in range(struct.unpack_from("<I", d, q + 48)[0]):
                    s = q + 56 + 68 * k
                    name = bytes(d[s:s + 16]).rstrip(b"\0")
                    sections[name] = struct.unpack_from("<III", d, s + 32)  # address, size, offset
            q += size
        caddr, csize, coff = sections[b"__cstring"]
        _, fsize, foff = sections[b"__cfstring"]
        constants = {}  # text -> CFString records: isa, flags, pointer, length
        for rec in range(base + foff, base + foff + fsize, 16):
            ptr, length = struct.unpack_from("<II", d, rec + 8)
            if caddr <= ptr < caddr + csize:
                at = base + coff + ptr - caddr
                constants.setdefault(bytes(d[at:at + length]), []).append((rec, at))
        found = {old: constants.get(old) for old in changes}
        for old, records in found.items():
            if not records:
                sys.exit(f"{old.decode()} not found: wrong app, or already patched")
            new = changes[old]
            assert len(new) <= len(old)
            for rec, at in records:
                d[at:at + len(old)] = new.ljust(len(old), b"\0")
                struct.pack_into("<I", d, rec + 12, len(new))
    return bytes(d)


EDITS = {
    "Main": lambda d: set_strings(d, {b"service.narvii.com": host.encode()}),
    # keep AltAmino's helper (it disables a signature check) but stop it redirecting to their server
    "aa-xp.dylib": lambda d: set_strings(d, {b"narvii.com": b"narvii.off", b"aminoapps.com": b"aminoapps.off",
                                             b"https://": b"http://"}),
}

done = set()
with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
    for info in zin.infolist():
        parts = info.filename.split("/")
        inside = "/".join(parts[2:]) if len(parts) > 2 and parts[0] == "Payload" else None
        if inside and (parts[2] in ("_CodeSignature", "PlugIns", "Watch") or parts[-1] == "embedded.mobileprovision"):
            continue
        data = zin.read(info)
        if inside in EDITS:
            data = EDITS[inside](data)
            done.add(inside)
            info.create_system, info.external_attr = 3, 0o100755 << 16
        elif inside == "Info.plist":
            p = plistlib.loads(data)
            p["NSAppTransportSecurity"] = {"NSAllowsArbitraryLoads": True}
            p["CFBundleDisplayName"] = "Revive Amino"
            data = plistlib.dumps(p, fmt=plistlib.FMT_BINARY)
        zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
if done != set(EDITS):
    sys.exit("this is not the AltAmino 1.8.8 IPA")
print(f"done -> {out}")
