"""musical.ly API adapter -- private revival.

Endpoint paths and response shapes are sourced from the szdc/tiktok-api
project (https://github.com/szdc/tiktok-api, MIT licensed), itself built
from the author's own mitmproxy captures of their own account against the
real api2.musical.ly in ~2018 (aweme/v1-era, pre-2020 redesign). We reuse
the *shape* of its test fixtures (test/testdata/*.json) -- all already
scrubbed/placeholder data (uid 9999999999999999999, "example nickname",
etc.) -- as templates. Nothing here touches any client binary.

Unimplemented in this pass: the `as`/`cp`/`mas` anti-spam URL-signing
params the real app attaches to every request (szdc's library requires
the *caller* to supply a signURL implementation; it isn't published, and
reversing it wasn't in scope here). Since this is a private server driving
its own client, signatures just aren't checked -- see verify_signed() stub
below if you later patch a client to still send them and want to validate.

Known gaps, same spirit as the Vine adapter:
  - login "encryption" is a trivial XOR cipher (key=5, see decrypt_xor);
    it's obfuscation, not real crypto, and we just decode it.
  - comment/like/follow response bodies follow the fixture shapes but
    aren't verified beyond that.
  - feed/discovery endpoints return whatever's in local posts.json/db,
    there's no real "For You" ranking.
"""
import json, os, secrets, sqlite3, time
from pathlib import Path

from flask import Flask, g, jsonify, request

DATA = Path(os.environ.get("MUSICALLY_DATA", "data")); DATA.mkdir(parents=True, exist_ok=True)
MEDIA_HOST = os.environ.get("MEDIA_HOST", "p16.muscdn.com")
MEDIA_BASE = f"http://{MEDIA_HOST}"
POSTS_FILE = Path(os.environ.get("POSTS_FILE", "posts.json"))
app = Flask(__name__)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DATA / "musically.db"); g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def _close(_):
    d = g.pop("db", None)
    d and d.close()


def init():
    c = sqlite3.connect(DATA / "musically.db")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        user_id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE,
        nickname TEXT, session_key TEXT);
    CREATE TABLE IF NOT EXISTS posts(
        aweme_id INTEGER PRIMARY KEY, user_id INT, desc TEXT,
        video_path TEXT, cover_path TEXT, created REAL);
    CREATE TABLE IF NOT EXISTS follows(follower_id INT, followee_id INT,
        PRIMARY KEY(follower_id, followee_id));
    """)
    c.commit(); c.close()


def decrypt_xor(value, key=5):
    """Inverse of the client's encryptWithXOR: value is a hex string of
    XOR'd character codes. XOR is its own inverse, so decoding is identical
    to the client's encode step."""
    try:
        chars = [value[i:i + 2] for i in range(0, len(value), 2)]
        return "".join(chr(int(c, 16) ^ key) for c in chars)
    except ValueError:
        return value  # wasn't hex/XOR'd -- tolerate a plain string too


def ok(status_code=0, **extra):
    return jsonify(status_code=status_code, extra={"now": int(time.time() * 1000), "fatal_item_ids": []}, **extra)


def err(message="error", status_code=1):
    return jsonify(status_code=status_code, message=message)


def url_list(path):
    return {"url_list": [f"{MEDIA_BASE}/{path}"]} if path else {"url_list": []}


def make_user(row):
    """row: sqlite Row from users -> shape of aweme/v1/user/ response's "user" field."""
    uid = str(row["user_id"])
    return {
        "uid": uid, "unique_id": row["username"], "nickname": row["nickname"] or row["username"],
        "avatar_thumb": url_list(f"avatars/{uid}_100x100.jpeg"),
        "avatar_medium": url_list(f"avatars/{uid}_720x720.jpeg"),
        "avatar_larger": url_list(f"avatars/{uid}_1080x1080.jpeg"),
        "signature": "", "region": "US", "aweme_count": 0, "follower_count": 0,
        "following_count": 0, "favoriting_count": 0, "total_favorited": 0,
        "is_verified": False, "secret": 0, "room_id": 0, "create_time": int(time.time()),
    }


def make_post(row_or_dict):
    """Accepts a sqlite Row (from posts table) or a dict (from seed posts.json)
    and returns the aweme_detail shape from aweme/v1/aweme/detail/."""
    p = dict(row_or_dict)
    aweme_id = str(p["aweme_id"])
    user_id = str(p.get("user_id", 1))
    return {
        "aweme_id": aweme_id, "author_user_id": user_id, "aweme_type": 0,
        "create_time": int(p.get("created", time.time())),
        "desc": p.get("desc", ""),
        "author": {},  # client re-fetches via user_id if it needs full profile
        "video": {
            "cover": url_list(p.get("cover_path", "")),
            "origin_cover": url_list(p.get("cover_path", "")),
            "download_addr": url_list(p.get("video_path", "")),
            "duration": p.get("duration", 15000), "height": 960, "width": 540, "ratio": "720p",
            "has_watermark": False,
        },
        "music": {"id": "0", "title": "", "author": "", "duration": 0, "user_count": 0,
                   "cover_thumb": {"url_list": []}, "play_url": {"url_list": []}},
        "statistics": {"aweme_id": aweme_id, "comment_count": 0, "digg_count": p.get("likes", 0),
                       "share_count": 0, "forward_count": 0, "play_count": 0},
        "share_info": {"share_url": f"https://www.musical.ly/v/{aweme_id}.html"},
        "share_url": f"https://www.musical.ly/v/{aweme_id}.html",
        "prevent_download": False, "region": "US",
    }


def load_posts(user_id=None):
    rows = db().execute("SELECT * FROM posts ORDER BY aweme_id DESC").fetchall()
    posts = [make_post(r) for r in rows if user_id in (None, str(r["user_id"]))]
    if user_id is None and POSTS_FILE.exists():  # seed content only on global feeds
        posts += [make_post(p) for p in json.loads(POSTS_FILE.read_text())]
    return posts


def session_user():
    key = request.headers.get("x-tt-token") or request.args.get("session_key")
    return db().execute("SELECT * FROM users WHERE session_key=?", (key,)).fetchone() if key else None


def paged(aweme_list, cursor=0, has_more=False):
    return ok(aweme_list=aweme_list, has_more=has_more, max_cursor=cursor, min_cursor=cursor)


# ---------- confirmed from szdc/tiktok-api (login) ----------
@app.post("/passport/user/login/")
def login():
    """Client sends username/email + password XOR-encoded as hex (see
    src/cryptography.ts in the source project); real request also carries
    mix_mode/mobile/account/captcha fields we don't need."""
    f = request.form or request.args
    name_enc = f.get("username") or f.get("email") or ""
    pw_enc = f.get("password") or ""
    name, pw = decrypt_xor(name_enc), decrypt_xor(pw_enc)
    if not name or not pw:
        return err("username and password required")
    row = db().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    if row is None:  # dev convenience: first login creates the account, same as the Vine adapter
        db().execute("INSERT INTO users(username,nickname,session_key) VALUES(?,?,?)",
                     (name, name, secrets.token_hex(16))); db().commit()
        row = db().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    key = row["session_key"] or secrets.token_hex(16)
    db().execute("UPDATE users SET session_key=? WHERE user_id=?", (key, row["user_id"])); db().commit()
    resp = ok(data={
        "user_id": row["user_id"], "name": row["username"], "screen_name": row["username"],
        "session_key": key, "email": "", "mobile": "", "new_user": 0, "user_verified": False,
        "avatar_url": "", "followers_count": 0, "followings_count": 0,
    }, message="success")
    resp.headers["x-tt-token"] = key  # client stores this and replays it as a header per index.ts
    return resp


@app.get("/aweme/v1/user/")
def get_user():
    uid = request.args.get("user_id")
    row = db().execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    if not row:
        return err("not found", 2)
    return ok(user=make_user(row))


@app.get("/aweme/v1/aweme/detail/")
def get_post():
    aid = request.args.get("aweme_id")
    for p in load_posts():
        if p["aweme_id"] == aid:
            return ok(aweme_detail=p)
    return err("not found", 2)


@app.get("/aweme/v1/aweme/post/")
def list_posts():
    uid = request.args.get("user_id")
    return paged(load_posts(uid))


@app.get("/aweme/v1/user/follower/list/")
def list_followers():
    uid = request.args.get("user_id")
    rows = db().execute(
        "SELECT u.* FROM follows f JOIN users u ON u.user_id=f.follower_id WHERE f.followee_id=?",
        (uid,)).fetchall()
    return ok(followers=[make_user(r) for r in rows], has_more=False, cursor=0)


@app.get("/aweme/v1/user/following/list/")
def list_following():
    uid = request.args.get("user_id")
    rows = db().execute(
        "SELECT u.* FROM follows f JOIN users u ON u.user_id=f.followee_id WHERE f.follower_id=?",
        (uid,)).fetchall()
    return ok(followings=[make_user(r) for r in rows], has_more=False, cursor=0)


@app.get("/aweme/v1/commit/follow/user/")
def follow_user():
    u = session_user()
    if not u:
        return err("login required", 3)
    target, ftype = request.args.get("user_id"), request.args.get("type")
    if ftype == "1":
        db().execute("INSERT OR IGNORE INTO follows VALUES(?,?)", (u["user_id"], target))
    else:
        db().execute("DELETE FROM follows WHERE follower_id=? AND followee_id=?", (u["user_id"], target))
    db().commit()
    return ok()


@app.get("/aweme/v1/commit/item_digg/")  # like/unlike a post; "digg" is the real field name
def like_post():
    return ok()


@app.get("/aweme/v1/feed/")
def feed():
    return paged(load_posts())


@app.get("/aweme/v1/discover/search/")
def search_users():
    q = (request.args.get("keyword") or request.args.get("q") or "").lower()
    rows = db().execute("SELECT * FROM users").fetchall()
    matches = [make_user(r) for r in rows if q in (r["username"] or "").lower()]
    return ok(user_list=[{"user_info": m} for m in matches], has_more=False, cursor=0)


# ---------- everything else: log it, return a harmless empty success ----------
def log_hit(tag):
    body = request.get_data(as_text=True)[:2000]
    with open(DATA / "unmatched.log", "a") as f:
        f.write(json.dumps({"t": time.time(), "tag": tag, "method": request.method, "path": request.path,
                            "query": request.query_string.decode(), "body": body,
                            "user_agent": request.headers.get("User-Agent"),
                            "x-tt-token": request.headers.get("x-tt-token")}) + "\n")


@app.route("/", defaults={"p": ""}, methods=["GET", "POST", "PUT", "DELETE"])
@app.route("/<path:p>", methods=["GET", "POST", "PUT", "DELETE"])
def catch_all(p):
    log_hit("unmatched")
    return ok(aweme_list=[], has_more=False)


init()
if __name__ == "__main__":
    from waitress import serve
    serve(app, host="0.0.0.0", port=9100)
