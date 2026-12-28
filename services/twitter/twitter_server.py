#!/usr/bin/env python3
"""Twitter for Android 7.47.0 private server, Python 3.8+ stdlib only.
  python twitter_server.py                               run the server
  python twitter_server.py adduser NAME you@x.test PASS  make an account (if in-app sign-up fails)
UNVERIFIED on a device. Request paths come from the app; OAuth signatures are not checked."""
import gzip, hashlib, hmac, json, os, re, secrets, sqlite3, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qsl, unquote, urlsplit

PORT = int(os.environ.get("PORT", 9700))
db = sqlite3.connect(Path(os.environ.get("TWITTER_DATA", Path(__file__).parent)) / "twitter.db", check_same_thread=False); db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, screen TEXT UNIQUE COLLATE NOCASE,
 email TEXT UNIQUE COLLATE NOCASE, salt BLOB, pw BLOB, token TEXT, created REAL);
CREATE TABLE IF NOT EXISTS tweets(id INTEGER PRIMARY KEY, uid INTEGER, text TEXT, reply INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS likes(uid INTEGER, tweet INTEGER, PRIMARY KEY(uid, tweet));
CREATE TABLE IF NOT EXISTS follows(uid INTEGER, other INTEGER, PRIMARY KEY(uid, other));""")
if "rt" not in [c[1] for c in db.execute("PRAGMA table_info(tweets)")]:
    db.execute("ALTER TABLE tweets ADD COLUMN rt INTEGER")  # id of the retweeted tweet
    db.commit()
lock = Lock()


class Fail(Exception):
    def __init__(self, status, code, message):
        self.status, self.body = status, {"errors": [{"code": code, "message": message}]}


def q(sql, *args):
    return db.execute(sql, args).fetchall()


def one(sql, *args):
    return db.execute(sql, args).fetchone()


def date(t):
    return time.strftime("%a %b %d %H:%M:%S +0000 %Y", time.gmtime(t))


def hashpw(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)


def add_user(name, screen, email, pw):
    screen = re.sub(r"\W", "", screen or name)[:15] or "user"
    if not (name and "@" in email and len(pw) >= 6):
        raise Fail(403, 366, "Name, email and a 6+ character password are required")
    if one("SELECT 1 FROM users WHERE email=?", email):
        raise Fail(403, 355, "That email is taken")
    while one("SELECT 1 FROM users WHERE screen=?", screen):
        screen = screen[:11] + str(secrets.randbelow(9999))
    salt = secrets.token_bytes(16)
    uid = db.execute("INSERT INTO users(name,screen,email,salt,pw,created) VALUES(?,?,?,?,?,?)",
                     (name[:50], screen, email, salt, hashpw(pw, salt), time.time())).lastrowid
    db.commit()
    return one("SELECT * FROM users WHERE id=?", uid)


def token_for(u):
    token = u["token"] or f"{u['id']}-{secrets.token_hex(20)}"
    db.execute("UPDATE users SET token=? WHERE id=?", (token, u["id"]))
    db.commit()
    return {"oauth_token": token, "oauth_token_secret": secrets.token_hex(20),
            "screen_name": u["screen"], "user_id": u["id"]}


def user(u, me=None):
    n = lambda sql: one(sql, u["id"])[0]
    return {"id": u["id"], "id_str": str(u["id"]), "name": u["name"], "screen_name": u["screen"], "description": "",
            "location": "", "url": None, "protected": False, "verified": False, "created_at": date(u["created"]),
            "followers_count": n("SELECT COUNT(*) FROM follows WHERE other=?"),
            "friends_count": n("SELECT COUNT(*) FROM follows WHERE uid=?"),
            "statuses_count": n("SELECT COUNT(*) FROM tweets WHERE uid=?"),
            "favourites_count": n("SELECT COUNT(*) FROM likes WHERE uid=?"), "listed_count": 0, "media_count": 0,
            "following": bool(me and one("SELECT 1 FROM follows WHERE uid=? AND other=?", me["id"], u["id"])),
            "followed_by": bool(me and one("SELECT 1 FROM follows WHERE uid=? AND other=?", u["id"], me["id"])),
            "profile_image_url_https": None, "default_profile": True, "default_profile_image": True,
            "entities": {"description": {"urls": []}}}


def get_tweet(tid):
    t = one("SELECT * FROM tweets WHERE id=?", tid)
    if not t:
        raise Fail(404, 144, "No such tweet")
    return t


def original(t):
    return get_tweet(t["rt"]) if t["rt"] else t


def tweet(t, me):
    o = original(t)
    parent = one("SELECT t.id, t.uid, u.screen FROM tweets t JOIN users u ON u.id=t.uid WHERE t.id=?", t["reply"])
    mine = one("SELECT id FROM tweets WHERE uid=? AND rt=?", me["id"], o["id"])
    text = t["text"]
    if t["rt"]:
        text = f"RT @{one('SELECT screen FROM users WHERE id=?', o['uid'])[0]}: {o['text']}"
    out = {"id": t["id"], "id_str": str(t["id"]), "full_text": text, "text": text,
           "display_text_range": [0, len(text)], "created_at": date(t["created"]), "lang": "en",
           "source": "Revive", "user_id": t["uid"], "user_id_str": str(t["uid"]),
           "conversation_id_str": str(t["reply"] or t["id"]),
           "in_reply_to_status_id": parent["id"] if parent else None,
           "in_reply_to_status_id_str": str(parent["id"]) if parent else None,
           "in_reply_to_user_id": parent["uid"] if parent else None,
           "in_reply_to_user_id_str": str(parent["uid"]) if parent else None,
           "in_reply_to_screen_name": parent["screen"] if parent else None,
           "favorite_count": one("SELECT COUNT(*) FROM likes WHERE tweet=?", o["id"])[0],
           "favorited": bool(one("SELECT 1 FROM likes WHERE uid=? AND tweet=?", me["id"], o["id"])),
           "retweet_count": one("SELECT COUNT(*) FROM tweets WHERE rt=?", o["id"])[0],
           "reply_count": one("SELECT COUNT(*) FROM tweets WHERE reply=?", o["id"])[0],
           "retweeted": bool(mine), "entities": {"hashtags": [], "symbols": [], "urls": [], "user_mentions": []}}
    if mine:
        out["current_user_retweet"] = {"id": mine["id"], "id_str": str(mine["id"])}
    if t["rt"]:
        out["retweeted_status_id_str"] = str(o["id"])
    return out


def full(t, me):
    out = dict(tweet(t, me), user=user(one("SELECT * FROM users WHERE id=?", t["uid"]), me))
    if t["rt"]:
        out["retweeted_status"] = full(original(t), me)
    return out


def timeline(rows, me, ordered=False):
    everything = {t["id"]: t for t in rows}
    for t in rows:  # a retweet needs the tweet it points to
        o = original(t)
        everything[o["id"]] = o
    users = {t["uid"] for t in everything.values()}
    entries = [{"entryId": f"tweet-{t['id']}",
                "sortIndex": str(10**18 - n if ordered else t["id"]),  # highest is shown first
                "content": {"item": {"content": {"tweet": {"id": str(t["id"]), "displayType": "Tweet"}}}}}
               for n, t in enumerate(rows)]
    return {"globalObjects": {"tweets": {str(i): tweet(t, me) for i, t in everything.items()},
                              "users": {str(i): user(one("SELECT * FROM users WHERE id=?", i), me) for i in users}},
            "timeline": {"id": "revive", "instructions": [{"addEntries": {"entries": entries}}]}}


def ios_timeline(rows, me):
    """Older format read by Twitter iOS 6.x. UNVERIFIED on a device."""
    data = timeline(rows, me)["globalObjects"]
    items = [{"tweet": {"id": str(t["id"]), "sort_index": str(t["id"])}} for t in rows]
    return {"twitter_objects": data, "response": {"timeline": items}}


def conversation(tid, me):
    focal = original(get_tweet(tid))
    above, t = [], focal
    while t["reply"] and len(above) < 20:
        t = one("SELECT * FROM tweets WHERE id=?", t["reply"])
        if not t:
            break
        above.insert(0, t)
    below = []

    def walk(parent, depth):
        for r in q("SELECT * FROM tweets WHERE reply=? ORDER BY id", parent):
            if len(below) < 100 and depth < 10:
                below.append(r)
                walk(r["id"], depth + 1)

    walk(focal["id"], 0)
    return timeline(above + [focal] + below, me, ordered=True)


def find_user(p):
    u = (one("SELECT * FROM users WHERE id=?", p["user_id"]) if p.get("user_id")
         else one("SELECT * FROM users WHERE screen=?", p.get("screen_name", "")))
    if not u:
        raise Fail(404, 50, "User not found")
    return u


def api(method, path, p, auth):
    if path == "/auth/1/xauth_password.json":
        who = p.get("x_auth_identifier", "").lstrip("@")
        u = one("SELECT * FROM users WHERE email=? OR screen=?", who, who)
        if not u or not hmac.compare_digest(u["pw"], hashpw(p.get("x_auth_password", ""), u["salt"])):
            raise Fail(401, 32, "Wrong username or password")
        return token_for(u)
    if path == "/1.1/account/create.json":
        u = add_user(p.get("name", ""), p.get("screen_name", ""), p.get("email", ""), p.get("password", ""))
        return dict(user(u), **token_for(u))
    if path == "/1.1/guest/activate.json":
        return {"guest_token": str(secrets.randbelow(10**18))}
    if path == "/oauth2/token":
        return {"token_type": "bearer", "access_token": secrets.token_hex(20)}

    found = re.search(r'oauth_token="([^"]+)"', auth)
    me = one("SELECT * FROM users WHERE token=?", unquote(found[1])) if found else None
    if not me:
        known = path.startswith(("/1.1/account/", "/1.1/statuses/", "/2/timeline/", "/1.1/users/",
                                 "/1.1/friendships/", "/1.1/favorites/"))
        kind = auth.split(" ")[0] or "no Authorization header"
        why = "token not recognised" if found else f"no login token ({kind})"
        print(f"  {'REFUSED' if known else 'unhandled'} {method} {path}: {why}")
        if known:
            raise Fail(401, 89, "Please log in")
        return {}

    if path == "/1.1/account/verify_credentials.json":
        return user(me, me)
    if path == "/1.1/account/settings.json":
        return {"screen_name": me["screen"], "language": "en", "protected": False, "geo_enabled": False}
    if path == "/1.1/statuses/update.json":
        text = p.get("status", "").strip()[:280]
        if not text:
            raise Fail(403, 170, "Empty tweet")
        reply = p.get("in_reply_to_status_id")
        reply = original(get_tweet(int(reply)))["id"] if reply else None
        tid = db.execute("INSERT INTO tweets(uid,text,reply,created) VALUES(?,?,?,?)",
                         (me["id"], text, reply, time.time())).lastrowid
        db.commit()
        return full(one("SELECT * FROM tweets WHERE id=?", tid), me)
    if path == "/2/timeline/home.json":  # small server: home shows everyone
        rows = [] if p.get("cursor") else q("SELECT * FROM tweets ORDER BY id DESC LIMIT 50")
        return timeline(rows, me)
    m = re.match(r"/2/timeline/profile/(\d+)\.json$", path)
    if m:
        return timeline([] if p.get("cursor") else q("SELECT * FROM tweets WHERE uid=? ORDER BY id DESC LIMIT 50", m[1]), me)
    m = re.match(r"/1\.1/statuses/(retweet|unretweet|destroy)/(\d+)\.json$", path)
    if m and method == "POST":
        action, t = m[1], get_tweet(m[2])
        o = original(t)
        if action == "retweet":
            mine = one("SELECT * FROM tweets WHERE uid=? AND rt=?", me["id"], o["id"])
            if not mine:
                tid = db.execute("INSERT INTO tweets(uid,text,created,rt) VALUES(?,'',?,?)",
                                 (me["id"], time.time(), o["id"])).lastrowid
                db.commit()
                mine = get_tweet(tid)
            return full(mine, me)
        if action == "unretweet":
            db.execute("DELETE FROM tweets WHERE uid=? AND rt=?", (me["id"], o["id"]))
            db.commit()
            return full(o, me)
        if t["uid"] != me["id"]:
            raise Fail(403, 183, "Not your tweet")
        out = full(t, me)
        db.execute("DELETE FROM likes WHERE tweet=?", (t["id"],))
        db.execute("DELETE FROM tweets WHERE id=? OR rt=?", (t["id"], t["id"]))
        db.commit()
        return out
    m = re.match(r"/2/timeline/conversation/(\d+)\.json$", path)
    if m:
        if p.get("cursor"):
            return timeline([], me)
        return conversation(m[1], me)
    if path == "/1.1/statuses/show.json":
        return full(get_tweet(p.get("id", 0)), me)
    if path in ("/1.1/timeline/home.json", "/1.1/timeline/user.json"):
        if p.get("cursor") or p.get("max_id"):
            rows = []
        elif path.endswith("user.json"):
            u = find_user(p) if p.get("user_id") or p.get("screen_name") else me
            rows = q("SELECT * FROM tweets WHERE uid=? ORDER BY id DESC LIMIT 50", u["id"])
        else:
            rows = q("SELECT * FROM tweets ORDER BY id DESC LIMIT 50")
        return ios_timeline(rows, me)
    if path == "/1.1/users/show.json":
        return user(find_user(p), me)
    if path in ("/1.1/friendships/create.json", "/1.1/friendships/destroy.json"):
        u = find_user(p)
        sql = "INSERT OR IGNORE INTO follows VALUES(?,?)" if "create" in path else "DELETE FROM follows WHERE uid=? AND other=?"
        db.execute(sql, (me["id"], u["id"]))
        db.commit()
        return user(u, me)
    if path in ("/1.1/favorites/create.json", "/1.1/favorites/destroy.json"):
        t = original(get_tweet(p.get("id", 0)))
        sql = "INSERT OR IGNORE INTO likes VALUES(?,?)" if "create" in path else "DELETE FROM likes WHERE uid=? AND tweet=?"
        db.execute(sql, (me["id"], t["id"]))
        db.commit()
        return full(t, me)
    print("unhandled:", method, path)
    return {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def body(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            out = bytearray()
            while True:
                size = int(self.rfile.readline().split(b";")[0], 16)
                if not size:
                    self.rfile.readline()
                    return bytes(out)
                if size < 0 or len(out) + size > 1 << 20:
                    raise ValueError("too large")
                out += self.rfile.read(size)
                self.rfile.readline()
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= 1 << 20:
            raise ValueError("too large")
        return self.rfile.read(n)

    def serve(self):
        url, status = urlsplit(self.path), 200
        params = dict(parse_qsl(url.query))
        try:
            data = self.body()
            if "x-www-form-urlencoded" in self.headers.get("Content-Type", ""):
                if self.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                params.update(parse_qsl(data.decode("utf-8", "replace")))
            with lock:
                out = api(self.command, re.sub("^/1/", "/1.1/", re.sub("//+", "/", url.path)), params, self.headers.get("Authorization", ""))
        except Fail as e:
            status, out = e.status, e.body
        except (ValueError, OSError):
            status, out = 400, {"errors": [{"code": 214, "message": "Bad request"}]}
        raw = json.dumps(out).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json;charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = serve

    def log_request(self, code="-", size="-"):
        print(int(code), self.command, urlsplit(self.path).path, flush=True)  # status first, no query strings


if __name__ == "__main__":
    if sys.argv[1:2] == ["adduser"] and len(sys.argv) == 5:
        try:
            u = add_user(sys.argv[2], sys.argv[2], sys.argv[3], sys.argv[4])
            print(f"Created @{u['screen']}")
        except Fail as e:
            print(e.body["errors"][0]["message"])
    else:
        print(f"Twitter revival server on port {PORT}  (Ctrl+C to stop)")
        if PORT != 80:  # the iOS app can only use port 80
            try:
                Thread(target=ThreadingHTTPServer(("0.0.0.0", 80), Handler).serve_forever, daemon=True).start()
                print("also on port 80 for iOS")
            except OSError as e:
                print(f"port 80 unavailable, so iOS can't connect: {e}")
        ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
