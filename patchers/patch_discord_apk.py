#!/usr/bin/env python3
"""Repoint Discord Android 9.8.8 at your own server and re-sign it.
usage: patch_discord_apk.py in.apk out.apk http://LAN_IP:9500
needs: apktool, zipalign, apksigner, keytool on PATH (APKTOOL env var may point to apktool.jar)"""
import os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

src, out, base = sys.argv[1], sys.argv[2], sys.argv[3].rstrip("/")
tool = ["java", "-jar", os.environ["APKTOOL"]] if "APKTOOL" in os.environ else ["apktool"]


def run(*args):
    exe = shutil.which(str(args[0]))  # also resolves .bat wrappers on Windows
    if not exe:
        sys.exit(f"'{args[0]}' not found on PATH")
    subprocess.run([exe, *map(str, args[1:])], check=True)


with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp) / "d"
    run(*tool, "d", "-q", "-o", d, src)
    hosts = re.compile(r"https://(?:cdn\.|status\.|dl\.)?discord(?:app)?\.(?:com|net|gg|gift)")
    n = 0
    for f in d.rglob("*.smali"):
        text = f.read_text(encoding="utf-8")
        new, k = hosts.subn(lambda _: base, text)
        if k:
            f.write_text(new, encoding="utf-8"); n += k
    if not n:
        sys.exit("no server addresses found: wrong APK?")
    # voice: the app insists on wss://, this server speaks ws://
    rtc = list(d.glob("smali*/com/discord/rtcconnection/RtcConnection$d.smali"))
    code = rtc[0].read_text(encoding="utf-8") if rtc else ""
    if '"wss"' not in code:
        sys.exit("voice connection code not found: wrong APK?")
    rtc[0].write_text(code.replace('"wss"', '"ws"'), encoding="utf-8")
    # allow plain HTTP to your LAN server
    xml = d / "res/xml"; xml.mkdir(parents=True, exist_ok=True)
    (xml / "revive_net.xml").write_text('<network-security-config><base-config cleartextTrafficPermitted="true"/></network-security-config>')
    mf = d / "AndroidManifest.xml"
    m = re.sub(r'\s+android:(networkSecurityConfig|usesCleartextTraffic)="[^"]*"', "", mf.read_text(encoding="utf-8"))
    m = m.replace("<application ", '<application android:networkSecurityConfig="@xml/revive_net" ', 1)
    m = re.sub(r'(<application [^>]*?android:label=)"[^"]*"', r'\1"Revive Chat"', m)
    mf.write_text(m, encoding="utf-8")
    unaligned, aligned = Path(tmp) / "u.apk", Path(tmp) / "a.apk"
    run(*tool, "b", "-q", "-o", unaligned, d)
    run("zipalign", "-f", "4", unaligned, aligned)
    ks = Path("revive.keystore")
    if not ks.exists():
        run("keytool", "-genkeypair", "-keystore", ks, "-storepass", "revive", "-alias", "r", "-keyalg", "RSA",
            "-validity", "10000", "-dname", "CN=Revive")
    run("apksigner", "sign", "--ks", ks, "--ks-pass", "pass:revive", "--out", out, aligned)
print(f"replaced {n} addresses -> {out}")
