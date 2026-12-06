#!/usr/bin/env bash
# Revive-server cert generator: one name-constrained private CA, per-app leaf
# certs (iOS-safe validity), and an Android APK re-signing key.
#
# Why per-app leaves instead of one leaf for everything (as the old script did):
#   - Caddy needs a cert per app block anyway (leaf-musically, leaf-snapchat, ...).
#   - Keeping each app's SANs on its own leaf means a compromise of one app's
#     private key doesn't also expose the others.
#
# Why the CA has nameConstraints: the CA key signs anything; without a
# constraint, a leaked ca.key lets someone mint a trusted cert for *any*
# domain on every device that installed ca.der. We scope it to only the
# domains this project actually revives.
#
# Platform differences this script accounts for:
#   Android: validity is unconstrained in practice; cert pins get patched
#            directly into the APK (see tools/patch_vine_apk.py), so Android
#            also needs an APK-signing keypair (apk.key/apk.pem) -- unrelated
#            to TLS, just for re-signing the patched binary.
#   iOS:     Apple rejects any leaf certificate with a validity period over
#            825 days, even when it chains to a fully-trusted user CA. The
#            CA cert itself has no such limit. iOS also needs the profile
#            installed *and* enabled under Certificate Trust Settings --
#            that's a device step, this script can't do it for you.
#
# Output layout:
#   certs/ca.pem  certs/ca.key  certs/ca.der      (CA; ca.der goes on every device)
#   certs/ca.pin                                   (SHA-1 of CA pubkey, for Android pin patch)
#   certs/apk.pem certs/apk.key                    (Android APK re-signing key; no iOS equivalent)
#   certs/<app>/leaf.pem  certs/<app>/leaf.key      (one leaf per app, iOS-safe validity)
#
# Usage:
#   bash gen_certs.sh                  # (re)generate everything below
#   bash gen_certs.sh --add-app NAME DNS1,DNS2,...   # add one app's leaf to an existing CA
#
# Re-run from scratch: delete certs/ca.pem first (this script refuses to
# touch an existing CA, since that would invalidate every leaf + every
# device that already trusts it).

set -euo pipefail
cd "$(dirname "$0")"

LEAF_DAYS=365          # well under Apple's 825-day ceiling; re-run yearly
CA_DAYS=3650           # CA validity has no iOS cap

# ---- app -> SAN list. Edit this to add/remove revived apps. -------------
declare -A APPS=(
  [vine]="api.vineapp.com,config.vineapp.com,media.vineapp.com,rtc.vineapp.com"
  [musically]="api.musical.ly,api2.musical.ly,www.musical.ly"
  [snapchat]="app.snapchat.com,auth.snapchat.com,accounts.snapchat.com,sks.snapchat.com"
)
# --------------------------------------------------------------------------

all_domains() {
  for v in "${APPS[@]}"; do echo "$v"; done | tr ',' '\n' | sort -u
}

gen_ca() {
  if [ -f ca.pem ]; then
    echo "ca.pem already exists; delete certs/ca.pem (and every leaf) to regenerate" >&2
    return 0
  fi
  echo "== generating CA (name-constrained to this project's domains) =="
  openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days "$CA_DAYS" -sha256 \
    -subj "/CN=Revive Private CA" \
    -addext "basicConstraints=critical,CA:true" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "nameConstraints=critical,$(all_domains | awk '{printf "permitted;DNS:%s,", $0}' | sed 's/,$//')"
  openssl x509 -in ca.pem -outform DER -out ca.der

  # SHA-1 of the CA's SubjectPublicKeyInfo -- the value Android's
  # PinningTrustManager / cert-pin patchers compare against.
  openssl x509 -in ca.pem -pubkey -noout \
    | openssl pkey -pubin -outform DER \
    | openssl dgst -sha1 | awk '{print $NF}' > ca.pin

  echo "== APK re-signing key (Android only; iOS has no equivalent step) =="
  openssl req -x509 -newkey rsa:2048 -nodes -keyout apk.key -out apk.pem -days 10000 -sha256 \
    -subj "/CN=Revive APK Signer"
}

gen_leaf() {
  local app="$1" sans="$2"
  local dir="$app"
  mkdir -p "$dir"
  local primary_cn
  primary_cn=$(echo "$sans" | cut -d, -f1)
  local san_ext
  san_ext=$(echo "$sans" | awk -F, '{s="subjectAltName=";for(i=1;i<=NF;i++){s=s "DNS:" $i; if(i<NF) s=s ","}; print s}')

  echo "== leaf for '$app': $sans (valid ${LEAF_DAYS}d) =="
  openssl req -newkey rsa:2048 -nodes -keyout "$dir/leaf.key" -out "$dir/leaf.csr" \
    -subj "/CN=$primary_cn"
  cat > "$dir/leaf.ext" <<EXT
basicConstraints=CA:false
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
$san_ext
EXT
  openssl x509 -req -in "$dir/leaf.csr" -CA ca.pem -CAkey ca.key -CAcreateserial \
    -out "$dir/leaf.pem" -days "$LEAF_DAYS" -sha256 -extfile "$dir/leaf.ext"
  rm -f "$dir/leaf.csr" "$dir/leaf.ext"
}

if [ "${1:-}" = "--add-app" ]; then
  [ -f ca.pem ] || { echo "no ca.pem yet; run with no args first" >&2; exit 1; }
  name="$2"; sans="$3"
  echo "NOTE: the CA's nameConstraints only cover domains present when the CA" >&2
  echo "was generated. Adding a brand-new domain here issues a leaf the CA" >&2
  echo "chain will reject until you delete ca.pem, add the app to the APPS" >&2
  echo "list above, and regenerate everything (new ca.der -> re-install on" >&2
  echo "every device)." >&2
  gen_leaf "$name" "$sans"
  exit 0
fi

gen_ca
for app in "${!APPS[@]}"; do
  gen_leaf "$app" "${APPS[$app]}"
done

echo
echo "done."
echo "CA pin (Android cert-pin patch target): $(cat ca.pin)"
echo "Install on devices: ca.der"
echo "  Android: Settings > Security > Install a certificate (CA)"
echo "  iOS:     AirDrop/install ca.der as a profile, THEN Settings > General >"
echo "           About > Certificate Trust Settings > enable full trust for it"
echo "           -- installing the profile alone is not enough on iOS."
echo "Caddy: point each app's TLS block at <app>/leaf.pem + <app>/leaf.key"
