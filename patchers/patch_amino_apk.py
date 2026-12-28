#!/usr/bin/env python3
"""Repoint Amino 2.0.24540 at your own server and re-sign it.
usage: patch_discord_apk.py in.apk out.apk http://LAN_IP:9500
needs: apktool, zipalign, apksigner, keytool on PATH (APKTOOL env var may point to apktool.jar)"""
import os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

src, out, base = sys.argv[1], sys.argv[2], sys.argv[3].rstrip("/")
host = base.split("://")[-1]  # IP:PORT
tool = ["java", "-jar", os.environ["APKTOOL"]] if "APKTOOL" in os.environ else ["apktool"]


def run(*args):
    exe = shutil.which(str(args[0]))  # also resolves .bat wrappers on Windows
    if not exe:
        sys.exit(f"'{args[0]}' not found on PATH")
    subprocess.run([exe, *map(str, args[1:])], check=True)


with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp) / "d"
    run(*tool, "d", "-q", "-o", d, src)
    def edit(name, fn):
        found = list(d.glob(f"smali*/com/narvii/util/{name}"))
        if not found:
            sys.exit(f"{name} not found: wrong APK?")
        code = found[0].read_text(encoding="utf-8")
        new, k = fn(code)
        if not k:
            sys.exit(f"nothing to change in {name}: wrong APK?")
        found[0].write_text(new, encoding="utf-8")
        return k

    n = edit("http/ApiRequest$Builder.smali", lambda c: re.subn(
        r'"(?:service|up1)\.narvii\.com"', f'"{host}"', c))
    edit("http/ApiRequest$Builder.smali", lambda c: (c.replace('"https://"', '"http://"'), c.count('"https://"')))
    n += edit("ws/WsService.smali", lambda c: re.subn(
        r"(\.method public getWsUrl\(\)Ljava/lang/String;).*?(\.end method)",
        lambda m: f'{m[1]}\n    .locals 1\n    const-string v0, "ws://{host}/"\n    return-object v0\n{m[2]}', c, flags=re.S))
    # allow plain HTTP to your LAN server
    xml = d / "res/xml"; xml.mkdir(parents=True, exist_ok=True)
    (xml / "revive_net.xml").write_text('<network-security-config><base-config cleartextTrafficPermitted="true"/></network-security-config>')
    mf = d / "AndroidManifest.xml"
    m = re.sub(r'\s+android:(networkSecurityConfig|usesCleartextTraffic)="[^"]*"', "", mf.read_text(encoding="utf-8"))
    m = m.replace("<application ", '<application android:networkSecurityConfig="@xml/revive_net" ', 1)
    m = re.sub(r'(<application [^>]*?android:label=)"[^"]*"', r'\1"Revive Amino"', m)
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
