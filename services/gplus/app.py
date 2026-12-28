"""Google+ 9.23.0 discovery adapter. Logs each plusi RPC with its protobuf decoded, replies with an empty message."""
import gzip, json, os, time
from pathlib import Path
from flask import Flask, Response, request

DATA = Path(os.environ.get("GPLUS_DATA", "data")); DATA.mkdir(parents=True, exist_ok=True)
app = Flask(__name__)

def varint(b, i):
    n = s = 0
    while True:
        c = b[i]; i += 1; n |= (c & 127) << s; s += 7
        if c < 128: return n, i

def decode(b, depth=0):
    """Schema-less protobuf: [field number, value] pairs. Raises if b is not protobuf."""
    out, i = [], 0
    while i < len(b):
        key, i = varint(b, i); field, kind = key >> 3, key & 7
        if not field: raise ValueError
        if kind == 0: v, i = varint(b, i)
        else:
            if kind == 2: n, i = varint(b, i)
            elif kind in (1, 5): n = 8 if kind == 1 else 4
            else: raise ValueError
            if i + n > len(b): raise ValueError
            raw, i = b[i:i + n], i + n
            v = raw.hex()
            if kind == 2:
                try: v = decode(raw, depth + 1) if depth < 12 else raw.hex()
                except (ValueError, IndexError):
                    v = raw.decode("utf-8", "replace")
        out.append([field, v])
    return out

def enc(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128); n >>= 7
    return bytes(out + bytes([n]))

def msg(field, data):
    """Length-delimited protobuf field."""
    return enc(field << 3 | 2) + enc(len(data)) + data

GAIA_ID = "100000000000000000001"   # the one test account
ACCOUNT_STATUS = 84541229           # extension number of class xvf
# default values for the sign-in settings, generated from the APK's field definitions
DEFAULTS = {
    76361095: "0800",
    86218167: "0800",
    50929367: "0a0012001a0022002a00",
    62714531: "0a0012001800",
    86321795: "08001000180020002800300038004800500058006000",
    73332144: "0a0012001a0020002800320208003a02080042020800520208005a020800",
    73344614: "0800",
    84358830: "0800",
    84991428: "",
}

REPLIES = {
    "/getmobileexperiments": msg(2, b""),          # no experiments
    "/mobileoutofboxflow": msg(2, b"\x10\x01"),    # first-run setup already done
}

def num(field, n):
    return enc(field << 3) + enc(n)

def batchfetch(req):
    """One result per requested item {1: extension number, 5: type}; extension left empty unless we have data."""
    out = b""
    for field, item in req if isinstance(req, list) else []:
        if field != 2 or not isinstance(item, list):
            continue
        d = dict(item)
        ext, kind = d[1], d.get(5, d[1])
        data = msg(1, GAIA_ID.encode()) if ext == ACCOUNT_STATUS else bytes.fromhex(DEFAULTS.get(ext, ""))
        print("  batchfetch item", ext, flush=True)
        out += msg(1, msg(1, num(1, kind) + msg(ext, data)))
    return out

@app.route("/", defaults={"p": ""}, methods=["GET", "POST"])
@app.route("/<path:p>", methods=["GET", "POST"])
def rpc(p):
    body = request.get_data()
    try:
        if body[:2] == b"\x1f\x8b": body = gzip.decompress(body)
        parsed = decode(body)
    except Exception:
        parsed = body[:4000].hex()
    with open(DATA / "unmatched.log", "a") as f:
        f.write(json.dumps({"t": time.time(), "method": request.method, "path": request.path,
                            "type": request.content_type, "body": parsed}) + "\n")
    print(request.method, request.path, len(body), flush=True)
    if request.path.endswith("/batchfetch"):
        reply = batchfetch(parsed)
    else:
        reply = next((v for k, v in REPLIES.items() if request.path.endswith(k)), b"")
    return Response(reply, content_type="application/x-protobuf")

if __name__ == "__main__":
    from waitress import serve
    serve(app, host="0.0.0.0", port=9800)
