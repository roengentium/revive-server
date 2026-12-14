#!/usr/bin/env bash
# Private CA + one leaf cert for all revived Vine hosts, plus an APK signing key.
# Output: ca.pem/ca.key, ca.der (install on the phone), leaf.pem/leaf.key (Caddy), ca.pin (for the APK patch),
#         apk.pem/apk.key (APK signing). Keep the .key files private.
set -euo pipefail
cd "$(dirname "$0")"
[ -f ca.pem ] && { echo "certs exist; delete them to regenerate"; exit 0; }

openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 3650 -sha256 \
  -subj "/CN=Revive Private CA" \
  -addext "basicConstraints=critical,CA:true" -addext "keyUsage=critical,keyCertSign,cRLSign"
openssl x509 -in ca.pem -outform DER -out ca.der

openssl req -newkey rsa:2048 -nodes -keyout leaf.key -out leaf.csr -subj "/CN=api.vineapp.com"
cat > leaf.ext <<EXT
basicConstraints=CA:false
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:api.vineapp.com,DNS:config.vineapp.com,DNS:media.vineapp.com,DNS:rtc.vineapp.com
EXT
openssl x509 -req -in leaf.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out leaf.pem -days 3650 -sha256 -extfile leaf.ext
rm -f leaf.csr leaf.ext ca.srl

# SHA-1 of the CA's SubjectPublicKeyInfo: the same value PinningTrustManager computes (getPublicKey().getEncoded()).
openssl x509 -in ca.pem -pubkey -noout | openssl pkey -pubin -outform DER | openssl dgst -sha1 | awk '{print $NF}' > ca.pin

openssl req -x509 -newkey rsa:2048 -nodes -keyout apk.key -out apk.pem -days 10000 -sha256 -subj "/CN=Revive APK Signer"
echo "done. pin: $(cat ca.pin)"
