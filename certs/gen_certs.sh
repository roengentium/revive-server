#!/usr/bin/env bash
# Private CA + one leaf cert for all revived Vine hosts, plus an APK signing key.
# Output: ca.pem/ca.key, ca.der (install on the phone), leaf.pem/leaf.key (Caddy), ca.pin (for the APK patch),
#         apk.pem/apk.key (APK signing). Keep the .key files private.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -f ca.pem ]; then

openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 3650 -sha256 \
  -subj "/CN=Revive Private CA" \
  -addext "basicConstraints=critical,CA:true" -addext "keyUsage=critical,keyCertSign,cRLSign"
openssl x509 -in ca.pem -outform DER -out ca.der

# SHA-1 of the CA's SubjectPublicKeyInfo: the same value PinningTrustManager computes (getPublicKey().getEncoded()).
openssl x509 -in ca.pem -pubkey -noout | openssl pkey -pubin -outform DER | openssl dgst -sha1 | awk '{print $NF}' > ca.pin

openssl req -x509 -newkey rsa:2048 -nodes -keyout apk.key -out apk.pem -days 10000 -sha256 -subj "/CN=Revive APK Signer"
fi

leaf() {  # name, SANs; existing certs are kept
  [ -f "$1.pem" ] && return 0
  openssl req -newkey rsa:2048 -nodes -keyout "$1.key" -out "$1.csr" -subj "/CN=Revive $1"
  printf "basicConstraints=CA:false\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n" "$2" > "$1.ext"
  openssl x509 -req -in "$1.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -out "$1.pem" -days 825 -sha256 -extfile "$1.ext"
  rm -f "$1.csr" "$1.ext"
}
leaf leaf-gplus "IP:192.168.1.253"
leaf leaf "DNS:api.vineapp.com,DNS:config.vineapp.com,DNS:media.vineapp.com,DNS:rtc.vineapp.com"
leaf leaf-musically "DNS:api.musical.ly,DNS:api2.musical.ly,DNS:www.musical.ly"
leaf leaf-snapchat "DNS:app.snapchat.com,DNS:auth.snapchat.com,DNS:accounts.snapchat.com,DNS:sks.snapchat.com"
leaf leaf-instagram "DNS:i.instagram.com,DNS:api.instagram.com,DNS:www.instagram.com"
leaf leaf-yikyak "DNS:us-central-api.yikyakapi.net,DNS:content.yikyakapi.net,DNS:notify.yikyakapi.net,DNS:bc.yikyakapi.net,DNS:signedup.yikyakapi.net,DNS:lv.yikyakapi.net,DNS:www.yikyakapp.com,DNS:api.parse.com"
