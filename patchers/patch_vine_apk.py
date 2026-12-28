#!/usr/bin/env python3
"""Patch Vine 5.14.0 so it trusts the private CA, and re-sign it (v1/JAR signature).

What it changes (and nothing else):
  1. classes.dex: replace the dead 'VERISIGN_CLASS1' pin (40 hex chars) with the SHA-1 of our CA's public key.
     Same length, so no offsets move. Then fix the dex SHA-1 signature + Adler32 checksum.
  2. META-INF: drop the old signature, write a new v1 signature with our own key.
Requires: python3, openssl.   Usage: patch_vine_apk.py in.apk out.apk certs/ca.pin certs/apk.key certs/apk.pem [--digest sha1]
"""
import base64, hashlib, subprocess, sys, tempfile, zipfile, zlib, struct, os

OLD_PIN = b"2343d148a255899b947d461a797ec04cfed170b7"   # VinePins VERISIGN_CLASS1


def fix_dex_header(d: bytearray):
    d[12:32] = hashlib.sha1(bytes(d[32:])).digest()
    d[8:12] = struct.pack("<I", zlib.adler32(bytes(d[12:])) & 0xFFFFFFFF)


def patch_dex(dex: bytes, new_pin: bytes) -> bytes:
    assert len(new_pin) == 40
    n = dex.count(OLD_PIN)
    if n != 1:
        sys.exit(f"expected exactly 1 occurrence of the pin string, found {n} (wrong APK version?)")
    i = dex.index(OLD_PIN)
    assert dex[i - 1] == 0x28 and dex[i + 40] == 0, "pin is not a standalone 40-char dex string"
    out = bytearray(dex)
    out[i:i + 40] = new_pin
    fix_dex_header(out)
    return bytes(out)


def wrap(line: str) -> bytes:  # JAR manifest lines: max 72 bytes; continuation lines start with a space
    b = line.encode()
    out, b = [b[:72]], b[72:]
    while b:
        out.append(b" " + b[:71]); b = b[71:]
    return b"\r\n".join(out) + b"\r\n"


def sign_v1(entries: dict, key, cert, alg="sha256"):
    h = lambda data: base64.b64encode(hashlib.new(alg, data).digest()).decode()
    hdr = "SHA-256-Digest" if alg == "sha256" else "SHA1-Digest"
    mf_main = b"Manifest-Version: 1.0\r\nCreated-By: revive-patcher\r\n\r\n"
    sections = {n: wrap(f"Name: {n}") + wrap(f"{hdr}: {h(d)}") + b"\r\n" for n, d in entries.items()}
    mf = mf_main + b"".join(sections.values())
    sf = (f"Signature-Version: 1.0\r\nCreated-By: revive-patcher\r\n{hdr.replace('Digest','Digest-Manifest')}: {h(mf)}\r\n\r\n").encode()
    sf += b"".join(wrap(f"Name: {n}") + wrap(f"{hdr}: {h(s)}") + b"\r\n" for n, s in sections.items())
    with tempfile.TemporaryDirectory() as t:
        open(f"{t}/sf", "wb").write(sf)
        subprocess.run(["openssl", "smime", "-sign", "-binary", "-noattr", "-md", alg, "-in", f"{t}/sf",
                        "-signer", cert, "-inkey", key, "-outform", "DER", "-out", f"{t}/rsa"], check=True)
        rsa = open(f"{t}/rsa", "rb").read()
    return mf, sf, rsa


def main():
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    alg = "sha1" if "--digest" in sys.argv and sys.argv[sys.argv.index("--digest") + 1] == "sha1" else "sha256"
    if alg == "sha1": a = [x for x in a if x != "sha1"]
    src, dst, pinfile, key, cert = a
    new_pin = open(pinfile).read().strip().lower().encode()
    zin = zipfile.ZipFile(src)
    entries, infos = {}, {}
    for zi in zin.infolist():
        if zi.is_dir() or (zi.filename.startswith("META-INF/") and zi.filename.rsplit(".", 1)[-1].upper() in ("SF", "RSA", "DSA", "EC", "MF")):
            continue
        data = zin.read(zi.filename)
        if zi.filename == "classes.dex":
            data = patch_dex(data, new_pin)
        entries[zi.filename], infos[zi.filename] = data, zi
    mf, sf, rsa = sign_v1(entries, key, cert, alg)
    with zipfile.ZipFile(dst, "w") as zout:
        for name, data in (("META-INF/MANIFEST.MF", mf), ("META-INF/CERT.SF", sf), ("META-INF/CERT.RSA", rsa)):
            zout.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data, zipfile.ZIP_DEFLATED)
        for name, data in entries.items():
            zi = zipfile.ZipInfo(name, infos[name].date_time)
            zi.compress_type, zi.external_attr = infos[name].compress_type, infos[name].external_attr
            zout.writestr(zi, data)
    print(f"wrote {dst} ({os.path.getsize(dst)} bytes), pin -> {new_pin.decode()}, digest={alg}")


if __name__ == "__main__":
    main()
