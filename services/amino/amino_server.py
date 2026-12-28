#!/usr/bin/env python3
"""Amino 2.0.24540 (April 2019) private server, Python 3.8+ stdlib only. Run: python amino_server.py
Response shapes follow the app's model classes, with AltAmino (github.com/altamino) consulted as a reference.
UNVERIFIED on a device. Unhandled requests are printed."""
import asyncio, base64, hashlib, hmac, json, os, re, secrets, socket, sqlite3, struct, time, uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

PORT = int(os.environ.get("PORT", 9600))
DATA = Path(os.environ.get("AMINO_DATA", Path(__file__).parent))
NDC = 1  # the one community
db = sqlite3.connect(DATA / "amino.db"); db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(uid TEXT PRIMARY KEY, nickname TEXT, email TEXT UNIQUE, salt BLOB, pw BLOB, sid TEXT, created REAL);
CREATE TABLE IF NOT EXISTS threads(tid TEXT PRIMARY KEY, ndc INTEGER, title TEXT, uid TEXT, created REAL);
CREATE TABLE IF NOT EXISTS messages(n INTEGER PRIMARY KEY, mid TEXT, tid TEXT, uid TEXT, content TEXT, type INTEGER, ref INTEGER, created REAL);""")
for tid, ndc, title in (("00000000-0000-0000-0000-000000000001", 0, "Global Lounge"),
                        ("00000000-0000-0000-0000-000000000002", NDC, "Community Chat")):
    db.execute("INSERT OR IGNORE INTO threads VALUES(?,?,?,'',?)", (tid, ndc, title, time.time()))
if "icon" not in [c[1] for c in db.execute("PRAGMA table_info(users)")]:
    db.execute("ALTER TABLE users ADD COLUMN icon TEXT")
db.commit()
MEDIA = DATA / "amino_media"
MEDIA.mkdir(exist_ok=True)
sockets = {}  # writer -> uid


class Fail(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def hashpw(secret, salt):
    return hashlib.scrypt(secret.encode(), salt=salt, n=2**14, r=8, p=1)


def one(sql, *args):
    return db.execute(sql, args).fetchone()


def profile(u):
    return {"uid": u["uid"], "nickname": u["nickname"], "icon": u["icon"], "status": 0, "role": 0, "level": 1,
            "reputation": 0, "membershipStatus": 1, "onlineStatus": 1, "createdTime": iso(u["created"]),
            "modifiedTime": iso(u["created"]), "extensions": {}, "mediaList": [], "membersCount": 0, "joinedCount": 0}


def account(u):
    return {"uid": u["uid"], "nickname": u["nickname"], "email": u["email"], "icon": u["icon"], "status": 0,
            "role": 0, "membershipStatus": 1, "securityLevel": 3, "createdTime": iso(u["created"]),
            "modifiedTime": iso(u["created"]), "activation": 1, "emailActivation": 1}


def community():
    return {"ndcId": NDC, "name": "Revived", "endpoint": "revived", "tagline": "Back from 2019", "icon": None,
            "status": 0, "joinType": 0, "listedStatus": 2, "probationStatus": 0, "primaryLanguage": "en",
            "membersCount": one("SELECT COUNT(*) FROM users")[0], "createdTime": iso(0), "modifiedTime": iso(0),
            "themePack": {"themeColor": "#2dbe60"}, "configuration": {}, "extensions": {}, "mediaList": []}


def message(m):
    u = one("SELECT * FROM users WHERE uid=?", m["uid"])
    return {"messageId": m["mid"], "threadId": m["tid"], "uid": m["uid"], "content": m["content"],
            "type": m["type"], "clientRefId": m["ref"], "createdTime": iso(m["created"]), "mediaType": 0,
            "extensions": {}, "includedInSummary": True, "author": profile(u)}


def thread(t):
    last = one("SELECT * FROM messages WHERE tid=? ORDER BY n DESC", t["tid"])
    users = db.execute("SELECT * FROM users LIMIT 50").fetchall()
    return {"threadId": t["tid"], "ndcId": t["ndc"], "type": 2, "title": t["title"], "content": "", "icon": None,
            "uid": t["uid"], "status": 0, "membershipStatus": 1, "condition": 1, "alertOption": 1,
            "membersCount": one("SELECT COUNT(*) FROM users")[0], "membersQuota": 1000, "isPinned": False,
            "membersSummary": [profile(u) for u in users], "extensions": {}, "createdTime": iso(t["created"]),
            "latestActivityTime": iso(last["created"] if last else t["created"]),
            "lastMessageSummary": message(last) if last else None}


def frame(obj, opcode=1):
    data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    n = len(data)
    head = bytes([0x80 | opcode, n]) if n < 126 else struct.pack("!BBH", 0x80 | opcode, 126, n) if n < 65536 \
        else struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + data


def push(msg, ndc):
    out = frame({"t": 1000, "o": {"ndcId": ndc, "chatMessage": msg, "alertOption": 1, "membershipStatus": 1}})
    for w in list(sockets):
        if not w.is_closing():
            w.write(out)


def session(u, new=False):
    sid = secrets.token_urlsafe(32)
    db.execute("UPDATE users SET sid=? WHERE uid=?", (sid, u["uid"]))
    db.commit()
    return {"sid": sid, "auid": u["uid"], "secret": "", "newAccount": new, "account": account(u),
            "userProfile": profile(u)}


def api(method, path, query, headers, j):
    m = re.match(r"/api/v1/(?:g|xx|x(\d+))/s(?:-x(\d+))?/(.*?)/?$", path)
    if not m:
        print("unhandled:", method, path)
        return {}
    ndc, p = int(m.group(1) or m.group(2) or 0), m.group(3)

    if p == "auth/register":
        email, secret = (j.get("email") or "").lower(), j.get("secret") or ""
        name = (j.get("nickname") or "").strip()[:32]
        if not (email and name and len(secret) >= 8):
            raise Fail(104, "Name, email and a 6+ character password are required")
        if one("SELECT 1 FROM users WHERE email=?", email):
            raise Fail(215, "That email is already registered")
        uid, salt = str(uuid.uuid4()), secrets.token_bytes(16)
        db.execute("INSERT INTO users(uid,nickname,email,salt,pw,sid,created) VALUES(?,?,?,?,?,'',?)", (uid, name, email, salt, hashpw(secret, salt), time.time()))
        return session(one("SELECT * FROM users WHERE uid=?", uid), True)
    if p == "auth/login":
        u = one("SELECT * FROM users WHERE email=?", (j.get("email") or "").lower())
        if not u or not hmac.compare_digest(u["pw"], hashpw(j.get("secret") or "", u["salt"])):
            raise Fail(200, "Wrong email or password")
        return session(u)
    if p.startswith("auth/") or p.startswith("device"):
        return {}  # email verification is skipped: any code is accepted

    sid = headers.get("ndcauth", "")[4:]
    me = one("SELECT * FROM users WHERE sid=?", sid) if sid else None
    if not me:
        raise Fail(105, "Please log in again")

    if p == "account/affiliations":
        return {"affiliations": [NDC]}
    if p == "block/full-list":
        return {"blockedUidList": [], "blockerUidList": []}
    if p == "wallet":
        return {"wallet": {"totalCoins": 0}}
    if p == "membership":
        return {"membership": None, "premiumFeatureEnabled": False,
                "hasAnyAndroidSubscription": False, "hasAnyAppleSubscription": False}
    if p.startswith("community-collection/view/"):
        return {"communityCollectionSections": [], "language": "en"}
    if p == "persona/interests" or p == "persona/interest":
        return {"pickedInterestList": [], "sections": []}
    if p == "chat/thread/explore/categories":
        return {"categoryList": [], "communityInfoMapping": {}}
    if p == "reminder/check":
        return {"reminderCheckResult": None, "reminderCheckResultInCommunities": {}}
    if p == "blog" or p.endswith("/feed/story"):
        return {"blogList": [], "paging": {}}
    if p.startswith("eventlog/") or p.startswith("client-config/") or p == "chat/thread-check/human-readable":
        return {}
    if p.startswith("user-profile/") and p.count("/") == 1 and method == "POST":
        if p.split("/")[1] != me["uid"]:
            raise Fail(110, "Not your profile")
        name = str(j.get("nickname") or me["nickname"])[:32]
        icon = str(j["icon"]) if j.get("icon") else me["icon"]
        db.execute("UPDATE users SET nickname=?, icon=? WHERE uid=?", (name, icon, me["uid"]))
        db.commit()
        return {"userProfile": profile(one("SELECT * FROM users WHERE uid=?", me["uid"]))}
    if p == "account":
        return {"account": account(me)}
    if p == "community/joined":
        return {"communityList": [community()], "userInfoInCommunities": {str(NDC): {"userProfile": profile(me)}}}
    if p in ("community/trending", "community/suggested", "community/search"):
        return {"communityList": [community()]}
    if p == "community/info":
        return {"community": community(), "isCurrentUserJoined": True, "currentUserInfo": {"userProfile": profile(me)}}
    if p.startswith("user-profile/") and p.count("/") == 1:
        u = one("SELECT * FROM users WHERE uid=?", p.split("/")[1])
        if not u:
            raise Fail(225, "No such user")
        return {"userProfile": profile(u)}
    if p == "chat/thread" and method == "GET":
        if query.get("type", "").startswith("exist"):
            return {"threadList": []}
        start, size = int(query.get("start", 0)), min(int(query.get("size", 25)), 100)
        rows = db.execute("SELECT * FROM threads WHERE ndc=? LIMIT ? OFFSET ?", (ndc, size, start)).fetchall()
        return {"threadList": [thread(t) for t in rows]}
    if p == "chat/thread":
        title = (j.get("title") or "New chat").strip()[:60]
        tid = str(uuid.uuid4())
        db.execute("INSERT INTO threads VALUES(?,?,?,?,?)", (tid, ndc, title, me["uid"], time.time()))
        db.commit()
        return {"thread": thread(one("SELECT * FROM threads WHERE tid=?", tid))}

    c = re.match(r"chat/thread/([0-9a-f-]+)(/.*)?$", p)
    if c:
        t = one("SELECT * FROM threads WHERE tid=? AND ndc=?", c.group(1), ndc)
        if not t:
            raise Fail(1600, "No such chat")
        sub = c.group(2) or ""
        if not sub:
            return {"thread": thread(t)}
        if sub.startswith("/member"):
            return {"memberList": [profile(u) for u in db.execute("SELECT * FROM users").fetchall()]} if method == "GET" else {}
        if sub == "/message" and method == "POST":
            content = str(j.get("content") or "")[:2000]
            if not content.strip():
                raise Fail(104, "Only text messages are supported")
            cur = db.execute("INSERT INTO messages(mid,tid,uid,content,type,ref,created) VALUES(?,?,?,?,?,?,?)",
                             (str(uuid.uuid4()), t["tid"], me["uid"], content, int(j.get("type") or 0),
                              int(j.get("clientRefId") or 0), time.time()))
            db.commit()
            out = message(one("SELECT * FROM messages WHERE n=?", cur.lastrowid))
            push(out, ndc)
            return {"message": out}
        if sub == "/message":
            size = min(int(query.get("size", 25)), 100)
            before = int(query.get("pageToken") or 2**62)
            rows = db.execute("SELECT * FROM messages WHERE tid=? AND n<? ORDER BY n DESC LIMIT ?",
                              (t["tid"], before, size)).fetchall()
            paging = {"nextPageToken": str(rows[-1]["n"])} if len(rows) == size else {}
            return {"messageList": [message(r) for r in rows], "paging": paging}
        return {}

    print("unhandled:", method, path, query.get("type", ""))
    return {}


async def websocket(reader, writer, headers, query):
    u = one("SELECT uid FROM users WHERE sid=?", headers.get("ndcauth", "")[4:] or "-")
    key = headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                 b"Sec-WebSocket-Accept: " + base64.b64encode(hashlib.sha1(key.encode()).digest()) + b"\r\n\r\n")
    if not u:
        return
    sockets[writer] = u["uid"]
    try:
        while True:
            a, b = await reader.readexactly(2)
            n = b & 127
            if n == 126:
                n = struct.unpack("!H", await reader.readexactly(2))[0]
            elif n == 127 or not b & 128:
                return
            mask = await reader.readexactly(4)
            data = bytes(x ^ mask[i % 4] for i, x in enumerate(await reader.readexactly(n)))
            if a & 15 == 8:
                return
            if a & 15 == 9:
                writer.write(frame(data, 10))
            elif a & 15 == 1 and json.loads(data).get("t") == 116:  # app-level ping
                writer.write(frame({"t": 117, "o": {}}))
    finally:
        sockets.pop(writer, None)


def upload(headers, body):
    ext = {b"\xff\xd8\xff": "jpg", b"\x89PN": "png", b"GIF": "gif"}.get(body[:3])
    if not ext:
        raise Fail(104, "Only JPEG, PNG and GIF images are supported")
    if not one("SELECT 1 FROM users WHERE sid=?", headers.get("ndcauth", "")[4:] or "-"):
        raise Fail(105, "Please log in again")
    name = f"{secrets.token_urlsafe(16)}.{ext}"
    (MEDIA / name).write_bytes(body)
    url = f"http://{headers['host']}/media/{name}"
    return {"mediaValue": url, "media": [100, url, None]}


async def read_body(reader, headers, limit=10 << 20):
    if headers.get("transfer-encoding", "").lower() == "chunked":
        body = bytearray()
        while True:
            size = int((await reader.readuntil(b"\r\n")).split(b";")[0], 16)
            if size == 0:
                while await reader.readuntil(b"\r\n") != b"\r\n":
                    pass
                return bytes(body)
            if size < 0 or len(body) + size > limit:
                raise ValueError("too large")
            body += await reader.readexactly(size)
            await reader.readexactly(2)
    length = int(headers.get("content-length", 0))
    if not 0 <= length <= limit:
        raise ValueError("too large")
    return await reader.readexactly(length)


async def handle(reader, writer):
    try:
        while True:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 120)
            first, *lines = head.decode("latin-1").split("\r\n")
            method, target, _ = first.split(" ")
            headers = {k.lower(): v.strip() for k, _, v in (x.partition(":") for x in lines if x)}
            url = urlsplit(target)
            query = dict(parse_qsl(url.query))
            if headers.get("upgrade", "").lower() == "websocket":
                await websocket(reader, writer, headers, query)
                return
            body = await asyncio.wait_for(read_body(reader, headers), 60)
            found = re.match(r"/media/([A-Za-z0-9_-]+\.(jpg|png|gif))$", url.path)
            if found and method == "GET" and (MEDIA / found[1]).is_file():
                data = (MEDIA / found[1]).read_bytes()
                kind = "jpeg" if found[2] == "jpg" else found[2]
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: image/{kind}\r\n"
                             f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
                await writer.drain()
                continue
            status, out = 200, {}
            try:
                if "/media/upload" in url.path and method == "POST":
                    out.update(upload(headers, body))
                else:
                    j = json.loads(body) if body[:1] == b"{" else {}
                    out.update(api(method, url.path, query, headers, j))
                out.update({"api:statuscode": 0, "api:message": "OK"})
            except Fail as e:
                status, out = 400, {"api:statuscode": e.code, "api:message": e.message}
            except (ValueError, TypeError, AttributeError):
                status, out = 400, {"api:statuscode": 104, "api:message": "Bad request"}
            out.update({"api:timestamp": iso(time.time()), "api:duration": "0.001s"})
            raw = json.dumps(out).encode()
            writer.write(f"HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\n"
                         f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw)
            await writer.drain()
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError,
            ConnectionError, ValueError, KeyError):
        pass
    finally:
        writer.close()


async def main():
    server = await asyncio.start_server(handle, "0.0.0.0", PORT)
    print(f"Amino revival server on port {PORT}  (Ctrl+C to stop)")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
