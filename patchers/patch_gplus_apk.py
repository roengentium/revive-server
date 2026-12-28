#!/usr/bin/env python3
"""Repoint Google+ 9.23.0 at your server.  usage: patch_gplus_apk.py in.apk out.apk LAN_IP
needs apktool (or APKTOOL=apktool.jar), zipalign, apksigner, keytool"""
import os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

if len(sys.argv) != 4: sys.exit(__doc__)
src, out, ip = sys.argv[1:]
tool = ["java", "-jar", os.environ["APKTOOL"]] if "APKTOOL" in os.environ else ["apktool"]
def run(*a): subprocess.run([shutil.which(str(a[0])) or str(a[0]), *map(str, a[1:])], check=True)

# every token request returns a dummy, so no real Google token reaches the server
STUB = """
    .locals 4
    invoke-static {}, Ljava/lang/System;->currentTimeMillis()J
    move-result-wide v1
    const-string v0, "revive-token"
    new-instance v3, Lnyj;
    invoke-direct {v3, v0, v1, v2}, Lnyj;-><init>(Ljava/lang/String;J)V
    return-object v3
"""
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp) / "d"
    run(*tool, "d", "-q", "-o", d, src)
    hosts = 0
    for f in d.glob("smali*/*.smali"):
        t = f.read_text(encoding="utf-8")
        new, k = re.subn(r'"www\.googleapis\.com/(plusi/v3/ozInternal|datamixer/v1)/"', rf'"{ip}/\1/"', t)
        if f.name == "nya.smali":
            new, n = re.subn(r"(\.method public final (?:declared-synchronized )?a\(Landroid/content/Context;Ljava/lang/String;\)Lnyb;).*?(\.end method)",
                             lambda m: m[1] + STUB + m[2], new, flags=re.S)
            if n != 1: sys.exit("token method not found: wrong APK version")
            stubbed = True
        if new != t: f.write_text(new, encoding="utf-8"); hosts += k
    if not hosts or "stubbed" not in globals(): sys.exit("wrong APK version")
    xml = d / "res/xml"; xml.mkdir(parents=True, exist_ok=True)
    (xml / "revive_net.xml").write_text('<network-security-config><base-config><trust-anchors>'
        '<certificates src="system"/><certificates src="user"/></trust-anchors></base-config></network-security-config>')
    fp = d / "res/xml/media_filepaths"
    if fp.exists() and not fp.read_bytes().startswith(b"<"):
        fp.write_text('<paths><external-path name="media" path="."/></paths>', encoding="utf-8")
    mf = d / "AndroidManifest.xml"
    m = re.sub(r'<uses-library[^>]*com\.google\.android\.maps[^>]*/>', '', mf.read_text(encoding="utf-8"))
    m = re.sub(r'\s+android:networkSecurityConfig="[^"]*"', "", m)
    mf.write_text(m.replace("<application ", '<application android:networkSecurityConfig="@xml/revive_net" ', 1), encoding="utf-8")
    u, al = Path(tmp) / "u.apk", Path(tmp) / "a.apk"
    run(*tool, "b", "-q", "-o", u, d)
    run("zipalign", "-f", "4", u, al)
    ks = Path("revive.keystore")
    if not ks.exists():
        run("keytool", "-genkeypair", "-keystore", ks, "-storepass", "revive", "-alias", "r", "-keyalg", "RSA", "-validity", "10000", "-dname", "CN=Revive")
    run("apksigner", "sign", "--ks", ks, "--ks-pass", "pass:revive", "--out", out, al)
print(f"changed {hosts} addresses -> {out}")
