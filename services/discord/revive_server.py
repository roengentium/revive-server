#!/usr/bin/env python3
"""Discord Android 9.8.8 private server. Python 3.8+ standard library only.
Run: python revive_server.py     (settings: PUBLIC_URL, PORT, INVITE_CODE)
Routes and top-level field names come from the decompiled client. Nested shapes follow the public v6 API
and are UNVERIFIED on a device; unknown requests are logged to unmatched.log."""
import asyncio, base64, hashlib, hmac, json, os, re, secrets, socket, sqlite3, struct, sys, threading, time, zlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

DATA = Path(os.environ.get("DISCORD_DATA", Path(__file__).with_name("data"))); DATA.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("PORT", 9500))


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        try:
            u.connect(("10.255.255.255", 1))  # sends nothing; just picks the outgoing interface
            return u.getsockname()[0]
        except OSError:
            return "127.0.0.1"


PUBLIC = os.environ.get("PUBLIC_URL", f"http://{lan_ip()}:{PORT}").rstrip("/")
INVITE_CODE = os.environ.get("INVITE_CODE", "")  # if set, registration needs it as the username suffix "#code"
GUILD, CHANNEL = "100000000000000001", "100000000000000002"
db = sqlite3.connect(DATA / "discord.db"); db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT, email TEXT UNIQUE, salt BLOB, pw BLOB, token TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, channel TEXT, author INTEGER, content TEXT, nonce TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS guilds(id TEXT PRIMARY KEY, name TEXT, owner INTEGER);
CREATE TABLE IF NOT EXISTS members(guild TEXT, uid INTEGER, PRIMARY KEY(guild, uid));
CREATE TABLE IF NOT EXISTS channels(id TEXT PRIMARY KEY, guild TEXT, name TEXT, type INTEGER, parent TEXT);
CREATE TABLE IF NOT EXISTS invites(code TEXT PRIMARY KEY, channel TEXT, inviter INTEGER);
CREATE TABLE IF NOT EXISTS dms(channel TEXT, uid INTEGER, PRIMARY KEY(channel, uid));
CREATE TABLE IF NOT EXISTS relationships(uid INTEGER, other INTEGER, type INTEGER, PRIMARY KEY(uid, other));
CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, message INTEGER, secret TEXT, name TEXT, size INTEGER, width INTEGER, height INTEGER);""")
sockets = {}  # websocket -> session dict
last_id = 0
voice = {}  # user id -> voice state
relay = None  # UDP audio relay
if "bot" not in [c[1] for c in db.execute("PRAGMA table_info(users)")]:
    db.execute("ALTER TABLE users ADD COLUMN bot INTEGER DEFAULT 0")
# the default server everybody belongs to (also upgrades an older data folder)
db.execute("INSERT OR IGNORE INTO guilds VALUES(?,'Revived',1)", (GUILD,))
db.execute("INSERT OR IGNORE INTO channels VALUES(?,?,'general',0,NULL)", (CHANNEL, GUILD))
db.execute("INSERT OR IGNORE INTO members SELECT ?, id FROM users WHERE bot=0", (GUILD,))
for (g,) in db.execute("SELECT id FROM guilds WHERE id NOT IN (SELECT guild FROM channels WHERE type=2)").fetchall():
    db.execute("INSERT INTO channels VALUES(?,?,'Voice',2,NULL)", (str(int(g) + 2 if g == GUILD else int(g) + (1 << 12)), g))
db.commit()


def snowflake():
    global last_id
    last_id = max(last_id + 1, (int(time.time() * 1000) - 1420070400000) << 22)
    return last_id


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def hashpw(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)


def user(row, private=False):
    u = {"id": str(row["id"]), "username": row["username"], "discriminator": "%04d" % (row["id"] % 9999 + 1),
         "avatar": None, "flags": 0, "bot": bool(row["bot"])}
    if private:
        u.update(email=row["email"], verified=True, mfa_enabled=False, premium=False, phone=None)
    return u


def member(row, gid):
    return {"user": user(row), "guild_id": gid, "roles": [], "joined_at": iso(0), "nick": None,
            "deaf": False, "mute": False}


def channel(c):
    return {"id": c["id"], "guild_id": c["guild"], "type": c["type"], "name": c["name"], "parent_id": c["parent"],
            "position": 0, "permission_overwrites": [], "topic": "", "nsfw": False, "last_message_id": None}


def member_ids(gid):
    return {r[0] for r in db.execute("SELECT uid FROM members WHERE guild=?", (gid,))}


def guild(gid):
    g = db.execute("SELECT * FROM guilds WHERE id=?", (gid,)).fetchone()
    rows = db.execute("SELECT u.* FROM users u JOIN members m ON m.uid=u.id WHERE m.guild=?", (gid,)).fetchall()
    chans = db.execute("SELECT * FROM channels WHERE guild=? ORDER BY rowid", (gid,)).fetchall()
    online = {x["uid"] for x in sockets.values() if x.get("uid")} & {r["id"] for r in rows}
    return {
        "id": gid, "name": g["name"], "icon": None, "splash": None, "banner": None, "owner_id": str(g["owner"]),
        "region": "us-east", "joined_at": iso(0), "large": False, "unavailable": False, "features": [],
        "verification_level": 0, "default_message_notifications": 0, "explicit_content_filter": 0,
        "mfa_level": 0, "afk_timeout": 300, "afk_channel_id": None,
        "system_channel_id": next((c["id"] for c in chans if c["type"] == 0), None),
        "premium_tier": 0, "member_count": len(rows), "emojis": [],
        "voice_states": [dict(v, member=None) for v in voice.values() if v["guild_id"] == gid],
        "roles": [{"id": gid, "name": "@everyone", "permissions": 104324673, "position": 0, "color": 0,
                   "hoist": False, "managed": False, "mentionable": False}],
        "channels": [channel(c) for c in chans],
        "members": [member(r, gid) for r in rows],
        "presences": [{"user": {"id": str(i)}, "status": "online", "game": None, "activities": []} for i in online],
    }


def my_guilds(uid):
    return [r[0] for r in db.execute("SELECT guild FROM members WHERE uid=? ORDER BY rowid", (uid,))]


def require_member(uid, gid):
    if uid not in member_ids(gid):
        raise PermissionError


def audience(c):
    if c["guild"]:
        return member_ids(c["guild"])
    return {r[0] for r in db.execute("SELECT uid FROM dms WHERE channel=?", (c["id"],))}


def dm(c, uid):
    others = db.execute("SELECT u.* FROM users u JOIN dms d ON d.uid=u.id WHERE d.channel=? AND u.id!=?",
                        (c["id"], uid)).fetchall()
    last = db.execute("SELECT MAX(id) FROM messages WHERE channel=?", (c["id"],)).fetchone()[0]
    return {"id": c["id"], "type": 1, "recipients": [user(r) for r in others],
            "last_message_id": str(last) if last else None}


def my_dms(uid):
    return db.execute("SELECT c.* FROM channels c JOIN dms d ON d.channel=c.id WHERE d.uid=?", (uid,)).fetchall()


def relationship(uid, other):
    r = db.execute("SELECT type FROM relationships WHERE uid=? AND other=?", (uid, other)).fetchone()
    return r[0] if r else 0


def relation(uid, other):
    row = db.execute("SELECT * FROM users WHERE id=?", (other,)).fetchone()
    return {"id": str(other), "type": relationship(uid, other), "user": user(row)}


def my_relationships(uid):
    return [relation(uid, r[0]) for r in db.execute("SELECT other FROM relationships WHERE uid=?", (uid,)).fetchall()]


def online_ids():
    return {x["uid"] for x in sockets.values() if x.get("uid")}


def friend_presences(uid):
    return [{"user": {"id": r["id"]}, "status": "online", "game": None, "activities": []}
            for r in my_relationships(uid) if r["type"] == 1 and int(r["id"]) in online_ids()]


async def presence(row, status):
    body = {"user": user(row), "status": status, "roles": [], "game": None, "activities": []}
    for g in my_guilds(row["id"]):
        await broadcast("PRESENCE_UPDATE", dict(body, guild_id=g), member_ids(g))
    friends = {int(r["id"]) for r in my_relationships(row["id"]) if r["type"] == 1}
    await broadcast("PRESENCE_UPDATE", body, friends)


def channel_row(req, me):
    c = db.execute("SELECT * FROM channels WHERE id=?", (req.match_info["cid"],)).fetchone()
    if not c or me["id"] not in audience(c):
        raise PermissionError
    return c


def message(m):
    a = db.execute("SELECT * FROM users WHERE id=?", (m["author"],)).fetchone()
    gid = db.execute("SELECT guild FROM channels WHERE id=?", (m["channel"],)).fetchone()[0]
    out = {"id": str(m["id"]), "channel_id": m["channel"], "guild_id": gid, "author": user(a),
            "content": m["content"], "timestamp": iso(m["ts"]), "edited_timestamp": None, "nonce": m["nonce"],
            "type": 0, "tts": False, "mention_everyone": False, "mentions": [], "mention_roles": [],
            "attachments": attachments(m["id"]), "embeds": [], "reactions": [], "pinned": False, "flags": 0}
    if not gid:
        del out["guild_id"]
    return out


def attachments(message_id):
    out = []
    for f in db.execute("SELECT * FROM files WHERE message=?", (message_id,)):
        # without a size the URL must not look like media, or the app crashes drawing it
        url_name = f["name"] if f["width"] and f["height"] else f["name"].replace(".", "_")
        url = f"{PUBLIC}/attachments/{f['secret']}/{url_name}"
        a = {"id": f["id"], "filename": f["name"], "size": f["size"], "url": url, "proxy_url": url}
        if f["width"]:
            a.update(width=f["width"], height=f["height"])
        out.append(a)
    return out


def auth(req):
    header = req.headers.get("authorization", "")
    is_bot = header.startswith("Bot ")
    row = db.execute("SELECT * FROM users WHERE token=?", (header[4:] if is_bot else header,)).fetchone()
    if not row or bool(row["bot"]) != is_bot:
        raise PermissionError
    return row


# ---------- minimal HTTP + WebSocket (stdlib) ----------
class Response:
    def __init__(self, data=None, status=200, raw=None, kind="application/json", extra=""):
        self.status, self.kind, self.extra = status, kind, extra
        self.body = raw if raw is not None else b"" if data is None else json.dumps(data).encode()


class Request:
    def __init__(self, method, target, headers, body):
        url = urlsplit(target)
        self.method, self.path, self.body = method, url.path, body
        self.query, self.headers = dict(parse_qsl(url.query)), headers
        self.content_type = headers.get("content-type", "").split(";")[0].strip()
        self.match_info = {}

    def json(self):
        data = json.loads(self.body or b"{}")
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        return data


class WebSocket:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    async def _frame(self, opcode, data):
        n = len(data)
        if n < 126:
            head = struct.pack("!BB", 0x80 | opcode, n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
        if self.writer.is_closing() or self.writer.transport.get_write_buffer_size() > 1 << 20:
            self.writer.close()  # dead or hopelessly slow client
            raise ConnectionError("client gone")
        self.writer.write(head + data)  # no await before this: keeps zlib stream order

    async def send_bytes(self, data):
        await self._frame(2, data)

    async def send_str(self, text):
        await self._frame(1, text.encode())

    async def close(self, code=1000):
        await self._frame(8, struct.pack("!H", code))

    async def messages(self):
        buf = b""
        while True:
            a, b = await self.reader.readexactly(2)
            op, n = a & 15, b & 127
            if n == 126:
                n = struct.unpack("!H", await self.reader.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", await self.reader.readexactly(8))[0]
            if not b & 0x80 or n + len(buf) > 65536:
                return
            mask = await self.reader.readexactly(4)
            data = bytes(c ^ mask[i % 4] for i, c in enumerate(await self.reader.readexactly(n)))
            if op == 8:
                return
            if op == 9:
                await self._frame(10, data)
            elif op in (0, 1, 2):
                buf += data
                if a & 0x80:
                    yield buf.decode(errors="replace")
                    buf = b""


# ---------- gateway ----------
async def send(ws, op, d, t=None):
    s = sockets[ws]
    if t:
        s["seq"] += 1
    # the app parses in order: "t" and "op" MUST come before "d"
    raw = json.dumps({"t": t, "s": s["seq"] if t else None, "op": op, "d": d}).encode()
    if s["z"]:  # zlib-stream: one shared compression context, sync-flushed per message
        await ws.send_bytes(s["z"].compress(raw) + s["z"].flush(zlib.Z_SYNC_FLUSH))
    else:
        await ws.send_str(raw.decode())


async def broadcast(t, d, uids):
    for ws, s in list(sockets.items()):
        if s.get("uid") in uids:
            try:
                await send(ws, 0, d, t)
            except ConnectionError:
                pass


async def gateway(req, ws):
    sockets[ws] = s = {"seq": 0, "uid": None,
                       "z": zlib.compressobj() if req.query.get("compress") == "zlib-stream" else None}
    try:
        await send(ws, 10, {"heartbeat_interval": 41250, "_trace": ["revive"]})
        async for text in ws.messages():
            p = json.loads(text)
            op, d = p.get("op"), p.get("d") or {}
            if op == 1:
                await send(ws, 11, None)
            elif op == 6:  # resume unsupported: ask the client to identify again
                await send(ws, 9, False)
            elif op == 2:
                me = db.execute("SELECT * FROM users WHERE token=?", (d.get("token"),)).fetchone()
                if not me:
                    await ws.close(code=4004)
                    break
                s["uid"], s["sid"] = me["id"], secrets.token_hex(16)
                await send(ws, 0, {
                    "v": 6, "user": user(me, True), "session_id": s["sid"], "guilds": [guild(g) for g in my_guilds(me["id"])],
                    "private_channels": [dm(c, me["id"]) for c in my_dms(me["id"])],
                    "relationships": my_relationships(me["id"]), "presences": friend_presences(me["id"]), "read_state": [],
                    "user_guild_settings": [], "notes": {}, "experiments": [], "guild_experiments": [],
                    "connected_accounts": [], "sessions": [], "analytics_token": "",
                    "user_settings": {"locale": "en-US", "status": "online", "theme": "dark",
                                      "guild_positions": my_guilds(me["id"]), "restricted_guilds": [], "show_current_game": False},
                }, "READY")
                await presence(me, "online")
            elif op == 4 and s["uid"]:
                await voice_update(ws, s, d)
            elif op not in (3, 4, 8, 14):
                log({"gateway": p.get("op")})
    finally:
        gone = sockets.pop(ws, None)
        if gone and voice.get(gone["uid"], {}).get("session_id") == gone.get("sid"):
            await leave_voice(gone["uid"])
        if gone and gone["uid"] and gone["uid"] not in online_ids():
            await presence(db.execute("SELECT * FROM users WHERE id=?", (gone["uid"],)).fetchone(), "offline")


# ---------- voice ----------
async def announce_voice(uid, state):
    me = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    gid = state["guild_id"]
    await broadcast("VOICE_STATE_UPDATE", dict(state, member=member(me, gid)), member_ids(gid))


async def leave_voice(uid):
    old = voice.pop(uid, None)
    if old:
        relay.drop(uid)
        await announce_voice(uid, dict(old, channel_id=None))


async def voice_update(ws, s, d):
    uid, cid = s["uid"], d.get("channel_id")
    if not cid:
        return await leave_voice(uid)
    c = db.execute("SELECT * FROM channels WHERE id=? AND type=2", (str(cid),)).fetchone()
    if not c or uid not in member_ids(c["guild"]):
        return
    old = voice.get(uid)
    moved = not old or old["channel_id"] != c["id"] or old["session_id"] != s["sid"]
    if old and moved:
        await leave_voice(uid)
    state = {"guild_id": c["guild"], "channel_id": c["id"], "user_id": str(uid), "session_id": s["sid"],
             "deaf": False, "mute": False, "self_deaf": bool(d.get("self_deaf")),
             "self_mute": bool(d.get("self_mute")), "self_video": False, "suppress": False}
    voice[uid] = state
    await announce_voice(uid, state)
    if moved:
        token = relay.tokens[uid] = secrets.token_hex(16)
        vlog(f"user {uid} joining, sending voice server {urlsplit(PUBLIC).netloc}")
        await send(ws, 0, {"token": token, "guild_id": c["guild"],
                           "endpoint": urlsplit(PUBLIC).netloc}, "VOICE_SERVER_UPDATE")


def vlog(*text):
    print(time.strftime("%H:%M:%S"), "voice:", *text, flush=True)


class Relay:
    """Voice gateway state plus a UDP forwarder. Everyone in a channel gets the same key,
    so audio packets are passed on without being decrypted."""

    def __init__(self):
        self.tokens, self.peers, self.keys, self.next_ssrc = {}, {}, {}, 1
        self.seen = {}  # ip -> UDP packets already printed

    def start(self, port):
        # a plain socket on its own thread: asyncio's UDP received nothing on PyPy for Windows
        self.transport = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.transport.bind(("0.0.0.0", port))
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        while True:
            try:
                data, addr = self.transport.recvfrom(4096)
                self.datagram_received(data, addr)
            except OSError:
                time.sleep(0.01)  # Windows raises this after a phone vanishes
            except Exception as e:
                vlog("relay error", repr(e))

    def drop(self, uid):
        self.tokens.pop(uid, None)
        peer = self.peers.pop(uid, None)
        if peer:
            if not any(p["room"] == peer["room"] for p in self.peers.values()):
                self.keys.pop(peer["room"], None)  # empty call: new key next time
            for other in self.others(peer["room"], uid):
                asyncio.ensure_future(say(other["ws"], 13, {"user_id": str(uid)}))
            asyncio.ensure_future(peer["ws"].close(4014))

    def others(self, room, uid):
        return [p for p in list(self.peers.values()) if p["room"] == room and p["uid"] != uid]

    def datagram_received(self, data, addr):
        count = self.seen[addr[0]] = self.seen.get(addr[0], 0) + 1
        if count <= 12:
            vlog(f"UDP from {addr[0]}:{addr[1]} length={len(data)} starts={data[:12].hex()}")
        if len(data) == 70 or (len(data) == 74 and data[:2] == b"\0\x01"):  # IP discovery
            offset = 4 if len(data) == 74 else 0
            ssrc = struct.unpack_from("!I", data, offset)[0]
            peer = next((p for p in list(self.peers.values()) if p["ssrc"] == ssrc), None)
            if peer:
                peer["addr"] = addr
                vlog(f"answered IP discovery for ssrc {ssrc}")
                head = struct.pack("!HHI", 2, 70, ssrc) if offset else struct.pack("!I", ssrc)
                port = struct.pack("!H" if offset else "<H", addr[1])
                self.transport.sendto(head + addr[0].encode().ljust(64, b"\0") + port, addr)
            else:
                vlog(f"discovery for unknown ssrc {ssrc}")
            return
        sender = next((p for p in list(self.peers.values()) if p["addr"] == addr), None)
        if not sender:
            return
        if len(data) == 8 or data[:2] == b"\x13\x37":  # keepalive / ping: echo
            self.transport.sendto(data, addr)
        elif len(data) > 12 and data[0] >> 6 == 2:  # RTP / RTCP
            for p in self.others(sender["room"], sender["uid"]):
                if p["addr"]:
                    self.transport.sendto(data, p["addr"])


async def say(ws, op, d):
    try:
        await ws.send_str(json.dumps({"op": op, "d": d}))
    except ConnectionError:
        pass


async def voice_gateway(ws):
    uid = peer = None
    try:
        await say(ws, 8, {"heartbeat_interval": 13750})
        async for text in ws.messages():
            p = json.loads(text)
            op, d = p.get("op"), p.get("d")
            if op == 3:
                await say(ws, 6, d)
            elif op == 0 and not peer:
                uid = int(d["user_id"])
                state = voice.get(uid)
                if (not state or state["session_id"] != d.get("session_id")
                        or not hmac.compare_digest(str(d.get("token")), relay.tokens.get(uid, ""))):
                    vlog("identify REJECTED", "no voice state" if not state else "session or token mismatch")
                    await ws.close(4004)
                    break
                peer = relay.peers[uid] = {"uid": uid, "ws": ws, "addr": None, "ssrc": relay.next_ssrc,
                                           "room": state["channel_id"], "speaking": False}
                relay.next_ssrc += 1
                vlog(f"user {uid} identified, ssrc {peer['ssrc']}, told to send UDP to "
                     f"{urlsplit(PUBLIC).hostname}:{PORT}")
                await say(ws, 2, {"ssrc": peer["ssrc"], "ip": urlsplit(PUBLIC).hostname, "port": PORT,
                                  "modes": ["xsalsa20_poly1305"], "heartbeat_interval": 13750})
            elif op == 1 and peer:  # select protocol
                vlog(f"user {uid} selected protocol: {d.get('data')}")
                key = relay.keys.setdefault(peer["room"], list(secrets.token_bytes(32)))
                await say(ws, 4, {"mode": "xsalsa20_poly1305", "secret_key": key, "audio_codec": "opus",
                                  "video_codec": "VP8", "media_session_id": secrets.token_hex(16)})
                for other in relay.others(peer["room"], uid):  # tell each side who owns which audio stream
                    await say(ws, 5, {"user_id": str(other["uid"]), "ssrc": other["ssrc"],
                                      "speaking": other["speaking"], "delay": 0})
                    await say(other["ws"], 5, {"user_id": str(uid), "ssrc": peer["ssrc"],
                                               "speaking": False, "delay": 0})
            elif op == 5 and peer:
                peer["speaking"] = bool(d.get("speaking"))
                for other in relay.others(peer["room"], uid):
                    await say(other["ws"], 5, {"user_id": str(uid), "ssrc": peer["ssrc"],
                                               "speaking": peer["speaking"], "delay": d.get("delay") or 0})
    finally:
        vlog(f"user {uid} voice socket closed")
        if peer and relay.peers.get(uid) is peer:
            relay.peers.pop(uid)
            for other in relay.others(peer["room"], uid):
                await say(other["ws"], 13, {"user_id": str(uid)})


# ---------- REST ----------
def log(entry):
    with open(DATA / "unmatched.log", "a") as f:
        f.write(json.dumps({"t": time.time(), **entry}) + "\n")


def bad(field, text):
    return Response({field: [text]}, status=400)


async def register(req):
    j = req.json()
    name, email, pw = (j.get("username") or "").strip(), (j.get("email") or "").lower(), j.get("password") or ""
    if INVITE_CODE:
        name, _, code = name.partition("#")
        if not hmac.compare_digest(code.encode(), INVITE_CODE.encode()):
            return bad("username", "Add #invitecode after your name")
    if not (name and email and len(pw) >= 6):
        return bad("password", "Name, email and a 6+ character password are required")
    salt, token = secrets.token_bytes(16), secrets.token_urlsafe(32)
    try:
        cur = db.execute("INSERT INTO users(username,email,salt,pw,token) VALUES(?,?,?,?,?)",
                         (name[:32], email, salt, hashpw(pw, salt), token))
    except sqlite3.IntegrityError:
        return bad("email", "Already registered")
    db.execute("INSERT INTO members VALUES(?,?)", (GUILD, cur.lastrowid))
    db.commit()
    row = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
    await broadcast("GUILD_MEMBER_ADD", member(row, GUILD), member_ids(GUILD))
    return Response({"token": token})


async def login(req):
    j = req.json()
    row = db.execute("SELECT * FROM users WHERE email=?", ((j.get("email") or "").lower(),)).fetchone()
    if not row or not hmac.compare_digest(row["pw"], hashpw(j.get("password") or "", row["salt"])):
        return bad("password", "Wrong email or password")
    return Response({"token": row["token"], "mfa": False})


async def history(req):
    channel_row(req, auth(req))
    q = req.query
    limit = max(1, min(int(q.get("limit", 50)), 100))
    rows = db.execute("SELECT * FROM messages WHERE channel=? AND id<? AND id>? ORDER BY id DESC LIMIT ?",
                      (req.match_info["cid"], int(q.get("before", 2**62)), int(q.get("after", 0)), limit))
    return Response([message(r) for r in rows.fetchall()])


def multipart(req):
    """Returns (fields, files) from a multipart/form-data upload."""
    boundary = req.headers["content-type"].split("boundary=", 1)[1].strip().strip('"').encode("latin-1")
    fields, files = {}, []
    for chunk in (b"\r\n" + req.body).split(b"\r\n--" + boundary)[1:]:
        head, sep, data = chunk[2:].partition(b"\r\n\r\n")
        if not sep:
            continue
        text = head.decode("utf-8", "replace")
        name, filename = re.search(r'\bname="([^"]*)"', text), re.search(r'\bfilename="([^"]*)"', text)
        if filename:
            files.append((filename.group(1), data))
        elif name:
            value = data.decode("utf-8", "replace")
            if "application/json" in text.lower():
                value = json.loads(value)
            fields[name.group(1)] = value
    if "payload_json" in fields:
        payload = fields.pop("payload_json")
        fields.update(payload if isinstance(payload, dict) else json.loads(payload))
    return fields, files


def image_size(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 24:
        return ("image/png",) + struct.unpack("!II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) > 10:
        return ("image/gif",) + struct.unpack("<HH", data[6:10])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data) and data[i] == 0xFF:
            marker, length = data[i + 1], struct.unpack("!H", data[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack("!HH", data[i + 5:i + 9])
                return "image/jpeg", width, height
            i += 2 + length
        return "image/jpeg", None, None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        kind = data[12:16]
        if kind == b"VP8X":
            return ("image/webp",) + tuple(int.from_bytes(data[i:i + 3], "little") + 1 for i in (24, 27))
        if kind == b"VP8 ":
            return ("image/webp",) + tuple(v & 0x3FFF for v in struct.unpack("<HH", data[26:30]))
        if kind == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return "image/webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return "application/octet-stream", None, None


def save_file(mid, filename, data):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[-80:].strip(".") or "file"
    fid, secret = str(snowflake()), secrets.token_urlsafe(16)
    (DATA / "files").mkdir(exist_ok=True)
    (DATA / "files" / secret).write_bytes(data)  # stored under a random name, never the sender's
    _, width, height = image_size(data)
    db.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?)", (fid, mid, secret, name, len(data), width, height))


async def download(req):
    secret = req.path.split("/")[2]
    row = db.execute("SELECT * FROM files WHERE secret=?", (secret,)).fetchone()
    if not row:
        return Response({"message": "Not found"}, 404)
    data = (DATA / "files" / row["secret"]).read_bytes()
    kind = image_size(data)[0]
    extra = "X-Content-Type-Options: nosniff\r\n"
    if not kind.startswith("image/"):
        extra += f"Content-Disposition: attachment; filename=\"{row['name']}\"\r\n"
    return Response(raw=data, kind=kind, extra=extra)


async def post_message(req):
    me = auth(req)
    c = channel_row(req, me)
    if req.content_type == "multipart/form-data":
        j, files = multipart(req)
    else:
        j, files = req.json(), []
    content = str(j.get("content") or "")[:2000]
    if not content.strip() and not files:
        return bad("content", "Empty message")
    uids = audience(c)
    if not c["guild"] and any(2 in (relationship(me["id"], u), relationship(u, me["id"])) for u in uids):
        return Response({"message": "Cannot send messages to this user", "code": 50007}, 403)
    first = not db.execute("SELECT 1 FROM messages WHERE channel=?", (c["id"],)).fetchone()
    mid = snowflake()
    nonce = j.get("nonce")
    db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?)",
               (mid, c["id"], me["id"], content, str(nonce) if nonce else None, time.time()))
    for filename, data in files:
        save_file(mid, filename, data)
    db.commit()
    out = message(db.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone())
    if first and not c["guild"]:  # make the DM appear for the other person
        for u in uids - {me["id"]}:
            await broadcast("CHANNEL_CREATE", dm(c, u), {u})
    await broadcast("MESSAGE_CREATE", out, uids)
    return Response(out)


async def typing(req):
    me = auth(req)
    c = channel_row(req, me)
    body = {"channel_id": c["id"], "user_id": str(me["id"]), "timestamp": int(time.time())}
    if c["guild"]:
        body["guild_id"] = c["guild"]
    await broadcast("TYPING_START", body, audience(c))
    return Response(status=204)


# ---------- friends and DMs ----------
def set_relationship(uid, other, kind):
    if kind:
        db.execute("INSERT OR REPLACE INTO relationships VALUES(?,?,?)", (uid, other, kind))
    else:
        db.execute("DELETE FROM relationships WHERE uid=? AND other=?", (uid, other))
    db.commit()


async def tell_relationship(uid, other):
    if relationship(uid, other):
        await broadcast("RELATIONSHIP_ADD", relation(uid, other), {uid})
    else:
        await broadcast("RELATIONSHIP_REMOVE", {"id": str(other), "type": 0}, {uid})


async def befriend(me, other):
    uid = me["id"]
    mine, theirs = relationship(uid, other), relationship(other, uid)
    if uid == other or theirs == 2:
        return Response({"message": "Friend request failed", "code": 80000}, 400)
    if mine == 1:
        return Response(status=204)
    if mine == 3:  # they asked first: accept
        set_relationship(uid, other, 1)
        set_relationship(other, uid, 1)
    else:
        set_relationship(uid, other, 4)
        set_relationship(other, uid, 3)
    await tell_relationship(uid, other)
    await tell_relationship(other, uid)
    if relationship(uid, other) == 1:  # show each other as online straight away
        for a, b in ((uid, other), (other, uid)):
            if b in online_ids():
                row = db.execute("SELECT * FROM users WHERE id=?", (b,)).fetchone()
                await broadcast("PRESENCE_UPDATE", {"user": user(row), "status": "online", "game": None,
                                                    "activities": []}, {a})
    return Response(status=204)


async def friend_request(req):
    me, j = auth(req), req.json()
    name, number = str(j.get("username") or ""), int(j.get("discriminator") or 0)
    for row in db.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (name,)).fetchall():
        if int(user(row)["discriminator"]) == number:
            return await befriend(me, row["id"])
    return Response({"message": "No user with that name and number", "code": 80004}, 400)


async def edit_relationship(req):
    me, other = auth(req), int(req.match_info["uid"])
    uid = me["id"]
    if not db.execute("SELECT 1 FROM users WHERE id=?", (other,)).fetchone():
        return Response({"message": "Unknown User"}, 404)
    if req.method == "PUT" and req.json().get("type") != 2:
        return await befriend(me, other)
    theirs_blocked = relationship(other, uid) == 2
    set_relationship(uid, other, 2 if req.method == "PUT" else 0)
    if not theirs_blocked:
        set_relationship(other, uid, 0)
        await tell_relationship(other, uid)
    await tell_relationship(uid, other)
    return Response(status=204)


async def relationships_list(req):
    return Response(my_relationships(auth(req)["id"]))


async def open_dm(req):
    me = auth(req)
    ids = [int(x) for x in req.json().get("recipients") or []]
    if len(ids) != 1 or ids[0] == me["id"] or not db.execute("SELECT 1 FROM users WHERE id=?", (ids[0],)).fetchone():
        return Response({"message": "Only one-to-one DMs are supported"}, 400)
    found = db.execute("SELECT a.channel FROM dms a JOIN dms b ON a.channel=b.channel WHERE a.uid=? AND b.uid=?",
                       (me["id"], ids[0])).fetchone()
    cid = found[0] if found else str(snowflake())
    if not found:
        db.execute("INSERT INTO channels VALUES(?,NULL,'',1,NULL)", (cid,))
        db.executemany("INSERT INTO dms VALUES(?,?)", [(cid, me["id"]), (cid, ids[0])])
        db.commit()
    out = dm(db.execute("SELECT * FROM channels WHERE id=?", (cid,)).fetchone(), me["id"])
    await broadcast("CHANNEL_CREATE", out, {me["id"]})
    return Response(out)


async def profile(req):
    me = auth(req)
    row = db.execute("SELECT * FROM users WHERE id=?", (req.match_info["uid"],)).fetchone()
    if not row:
        return Response({"message": "Unknown User"}, 404)
    shared = [{"id": g, "nick": None} for g in my_guilds(row["id"]) if me["id"] in member_ids(g)]
    return Response({"user": user(row), "connected_accounts": [], "mutual_guilds": shared, "premium_since": None})


async def empty_list(req):
    auth(req)
    return Response([])


async def catch_all(req):
    log({"method": req.method, "path": req.path})  # no headers or bodies: they hold tokens and passwords
    lists = ("mentions", "pins", "bans", "invites", "emojis", "integrations", "connections", "gifts",
             "gift-codes", "subscriptions", "subscription-slots", "payment-sources", "entitlements",
             "tokens", "library", "public")
    if req.method == "GET" and (req.path.rsplit("/", 1)[-1] in lists or "/reactions/" in req.path):
        return Response([])
    return Response({})


# ---------- servers, channels, invites ----------
REGIONS = [{"id": "us-east", "name": "Home LAN", "optimal": True, "deprecated": False, "custom": False}]


async def regions(req):
    return Response(REGIONS)


async def create_guild(req):
    me = auth(req)
    name = (req.json().get("name") or "").strip()[:100]
    if len(name) < 2:
        return bad("name", "Use at least 2 characters")
    gid, cid = str(snowflake()), str(snowflake())
    db.execute("INSERT INTO guilds VALUES(?,?,?)", (gid, name, me["id"]))
    db.execute("INSERT INTO channels VALUES(?,?,'general',0,NULL)", (cid, gid))
    db.execute("INSERT INTO channels VALUES(?,?,'Voice',2,NULL)", (str(snowflake()), gid))
    db.execute("INSERT INTO members VALUES(?,?)", (gid, me["id"]))
    db.commit()
    out = guild(gid)
    await broadcast("GUILD_CREATE", out, {me["id"]})
    return Response(out, 201)


async def create_channel(req):
    me, gid, j = auth(req), req.match_info["gid"], req.json()
    g = db.execute("SELECT owner FROM guilds WHERE id=?", (gid,)).fetchone()
    if not g or g["owner"] != me["id"]:
        return Response({"message": "Only the owner can add channels"}, 403)
    name, kind = (j.get("name") or "").strip()[:100], int(j.get("type") or 0)
    if not name or kind not in (0, 2, 4):
        return bad("name", "Invalid channel")
    cid, parent = str(snowflake()), j.get("parent_id")
    db.execute("INSERT INTO channels VALUES(?,?,?,?,?)", (cid, gid, name, kind, str(parent) if parent else None))
    db.commit()
    out = channel(db.execute("SELECT * FROM channels WHERE id=?", (cid,)).fetchone())
    await broadcast("CHANNEL_CREATE", out, member_ids(gid))
    return Response(out, 201)


def invite(code):
    i = db.execute("SELECT * FROM invites WHERE code=?", (code,)).fetchone()
    c = i and db.execute("SELECT * FROM channels WHERE id=?", (i["channel"],)).fetchone()
    if not c:
        return None
    g = guild(c["guild"])
    who = db.execute("SELECT * FROM users WHERE id=?", (i["inviter"],)).fetchone()
    return {"code": code, "guild": {k: g[k] for k in ("id", "name", "icon", "splash", "features")},
            "channel": {"id": c["id"], "name": c["name"], "type": c["type"]}, "inviter": user(who),
            "approximate_member_count": g["member_count"], "approximate_presence_count": len(g["presences"]),
            "max_age": 0, "max_uses": 0, "uses": 0, "temporary": False, "revoked": False, "created_at": iso(0)}


async def create_invite(req):
    me = auth(req)
    c = channel_row(req, me)
    if not c["guild"]:
        return Response({"message": "No invites for DMs"}, 403)
    cid = c["id"]
    old = db.execute("SELECT code FROM invites WHERE channel=? AND inviter=?", (cid, me["id"])).fetchone()
    code = old["code"] if old else secrets.token_hex(4)
    if not old:
        db.execute("INSERT INTO invites VALUES(?,?,?)", (code, cid, me["id"]))
        db.commit()
    return Response(invite(code))


async def use_invite(req):
    me = auth(req)
    out = invite(req.match_info["code"])
    if not out:
        return Response({"message": "Unknown Invite", "code": 10006}, 404)
    gid = out["guild"]["id"]
    if req.method == "POST" and me["id"] not in member_ids(gid):
        db.execute("INSERT INTO members VALUES(?,?)", (gid, me["id"]))
        db.commit()
        await broadcast("GUILD_CREATE", guild(gid), {me["id"]})
        await broadcast("GUILD_MEMBER_ADD", member(me, gid), member_ids(gid) - {me["id"]})
    return Response(out)


async def leave_guild(req):
    me, gid = auth(req), req.match_info["gid"]
    require_member(me["id"], gid)
    owner = db.execute("SELECT owner FROM guilds WHERE id=?", (gid,)).fetchone()[0]
    if gid == GUILD or owner == me["id"]:
        return Response({"message": "You can't leave this server"}, 400)
    db.execute("DELETE FROM members WHERE guild=? AND uid=?", (gid, me["id"]))
    db.commit()
    await broadcast("GUILD_DELETE", {"id": gid, "unavailable": False}, {me["id"]})
    await broadcast("GUILD_MEMBER_REMOVE", {"guild_id": gid, "user": user(me)}, member_ids(gid))
    return Response(status=204)


async def delete_guild(req):
    me, gid = auth(req), req.match_info["gid"]
    g = db.execute("SELECT owner FROM guilds WHERE id=?", (gid,)).fetchone()
    if not g or g["owner"] != me["id"] or gid == GUILD:
        return Response({"message": "You can't delete this server"}, 403)
    uids = member_ids(gid)
    for q in ("DELETE FROM messages WHERE channel IN (SELECT id FROM channels WHERE guild=?)",
              "DELETE FROM invites WHERE channel IN (SELECT id FROM channels WHERE guild=?)",
              "DELETE FROM channels WHERE guild=?", "DELETE FROM members WHERE guild=?", "DELETE FROM guilds WHERE id=?"):
        db.execute(q, (gid,))
    db.commit()
    await broadcast("GUILD_DELETE", {"id": gid, "unavailable": False}, uids)
    return Response(status=204)


def route(req):
    method, path = req.method, req.path
    if method == "GET" and path.startswith("/attachments/") and path.count("/") == 3:
        return download
    if (method, path) == ("POST", "/api/v6/auth/register"):
        return register
    if (method, path) == ("POST", "/api/v6/auth/login"):
        return login
    if (method, path) == ("POST", "/api/v6/guilds"):
        return create_guild
    parts = path.strip("/").split("/")
    if parts[:2] == ["api", "v6"]:
        rest = parts[2:]
        if rest == ["users", "@me", "relationships"]:
            return {"GET": relationships_list, "POST": friend_request}.get(method, catch_all)
        if len(rest) == 4 and rest[:3] == ["users", "@me", "relationships"] and method in ("PUT", "DELETE"):
            req.match_info["uid"] = rest[3]
            return edit_relationship
        if method == "POST" and len(rest) == 3 and rest[0] == "users" and rest[2] == "channels":
            return open_dm
        if method == "GET" and len(rest) == 3 and rest[0] == "users" and rest[2] in ("profile", "relationships"):
            req.match_info["uid"] = rest[1]
            return profile if rest[2] == "profile" else empty_list
        if method == "GET" and (rest == ["voice", "regions"] or
                                (len(rest) == 3 and rest[0] == "guilds" and rest[2] == "regions")):
            return regions
        if len(rest) == 3 and rest[0] == "guilds":
            req.match_info["gid"] = rest[1]
            if method == "POST" and rest[2] == "channels":
                return create_channel
            if method == "POST" and rest[2] == "delete":
                return delete_guild
        if method == "DELETE" and len(rest) == 4 and rest[:3] == ["users", "@me", "guilds"]:
            req.match_info["gid"] = rest[3]
            return leave_guild
        if len(rest) == 2 and rest[0] in ("invite", "invites") and method in ("GET", "POST"):
            req.match_info["code"] = rest[1]
            return use_invite
    if len(parts) == 5 and parts[:3] == ["api", "v6", "channels"]:
        req.match_info["cid"] = parts[3]
        found = {("GET", "messages"): history, ("POST", "messages"): post_message,
                 ("POST", "typing"): typing,
                 ("POST", "invites"): create_invite}.get((method, parts[4]))
        if found:
            return found
    return catch_all


async def current_user(req):
    return Response(user(auth(req), True))


async def dispatch(req):
    req.path = req.path.replace("/api/v7/", "/api/v6/", 1)
    if req.path == "/api/v6/users/@me" and req.method == "GET":
        req.handler = current_user
    if req.path == "/api/v6/gateway/bot":
        return Response({"url": PUBLIC.replace("http", "ws", 1) + "/gateway", "shards": 1,
                         "session_start_limit": {"total": 1000, "remaining": 1000, "reset_after": 0}})
    if req.path == "/api/v6/gateway":
        return Response({"url": PUBLIC.replace("http", "ws", 1) + "/gateway"})
    if req.path == "/api/v6/experiments":
        return Response({"fingerprint": secrets.token_hex(12), "assignments": []})
    try:
        return await (getattr(req, "handler", None) or route(req))(req)
    except PermissionError:
        return Response({"message": "401: Unauthorized"}, 401)
    except (ValueError, TypeError, AttributeError, OverflowError):
        return Response({"message": "Bad request"}, 400)


async def read_chunked(reader, limit):
    body = bytearray()
    while True:
        size = int((await reader.readuntil(b"\r\n")).split(b";")[0], 16)
        if size == 0:
            while await reader.readuntil(b"\r\n") != b"\r\n":
                pass  # trailers
            return bytes(body)
        if size < 0 or len(body) + size > limit:
            raise ValueError("upload too large")
        body += await reader.readexactly(size)
        if await reader.readexactly(2) != b"\r\n":
            raise ValueError("bad chunk")


async def handle(reader, writer):
    try:
        while True:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 120)
            first, *lines = head.decode("latin-1").split("\r\n")
            method, target, _ = first.split(" ")
            headers = {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in lines if x)}
            url = urlsplit(target)
            is_voice = url.path in ("", "/") and "v" in dict(parse_qsl(url.query))
            if headers.get("upgrade", "").lower() == "websocket" and (is_voice or url.path.rstrip("/") == "/gateway"):
                guid = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                accept = base64.b64encode(hashlib.sha1((headers["sec-websocket-key"] + guid).encode()).digest())
                writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                             b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
                ws = WebSocket(reader, writer)
                await (voice_gateway(ws) if is_voice else gateway(Request(method, target, headers, b""), ws))
                return
            limit = 9 << 20
            if headers.get("expect", "").lower() == "100-continue":
                writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
            if headers.get("transfer-encoding", "").lower() == "chunked":
                body = await asyncio.wait_for(read_chunked(reader, limit), 120)
            else:
                length = int(headers.get("content-length", 0))
                if not 0 <= length <= limit or "transfer-encoding" in headers:
                    return
                body = await asyncio.wait_for(reader.readexactly(length), 120)
            res = await dispatch(Request(method, target, headers, body))
            writer.write(f"HTTP/1.1 {res.status} OK\r\nContent-Type: {res.kind}\r\n{res.extra}"
                         f"Content-Length: {len(res.body)}\r\n\r\n".encode() + res.body)
            await writer.drain()
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError,
            ConnectionError, ValueError, KeyError):
        pass
    finally:
        writer.close()


def add_bot(name, server):
    g = db.execute("SELECT id FROM guilds WHERE name=?", (server,)).fetchone()
    if not g:
        sys.exit("No server called %r. Servers: %s" % (server, ", ".join(r[0] for r in db.execute("SELECT name FROM guilds"))))
    row = db.execute("SELECT * FROM users WHERE bot=1 AND username=?", (name,)).fetchone()
    if row:
        uid, token = row["id"], row["token"]
    else:
        token = secrets.token_urlsafe(32)
        uid = db.execute("INSERT INTO users(username,token,bot) VALUES(?,?,1)", (name, token)).lastrowid
    db.execute("INSERT OR IGNORE INTO members VALUES(?,?)", (g["id"], uid))
    db.commit()
    print(f"Bot {name!r} is in {server!r}. Token:\n{token}")


async def main():
    global relay
    relay = Relay()
    relay.start(PORT)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as test:
        test.sendto(b"selftest", (urlsplit(PUBLIC).hostname, PORT))
    await asyncio.sleep(0.5)
    print("UDP self-test:", "OK" if relay.seen else "FAILED (no packet received)")
    server = await asyncio.start_server(handle, "0.0.0.0", PORT)
    print(f"Revive server on {PUBLIC}  (Ctrl+C to stop)")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:2] == ["addbot"]:
        if len(sys.argv) != 4:
            sys.exit('usage: revive_server.py addbot BOTNAME "SERVER NAME"')
        add_bot(sys.argv[2], sys.argv[3])
        sys.exit()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
