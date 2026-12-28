"""musical.ly 7.6.0 API adapter (private revival).
Schema confirmed against a community reference server for 7.3.0 (same "aweme" API
family ByteDance shares across musical.ly/TikTok/Douyin): envelope {"status_code":0,...},
feed shape {"aweme_list":[...], "cursor", "has_more"}. The client attaches a large set
of signed/device-fingerprint params (aid, as, cp, mas, device_id, etc.) to nearly every
request; we never validate them, same as the reference server, since we control the
server and don't need to satisfy ByteDance's real signature check.
Endpoints beyond login/feed/user/comments are NOT confirmed against the real 7.6.0
client yet: unmatched requests are logged in full (data/unmatched.log).
"""
import json, os, secrets, sqlite3, time
from pathlib import Path

from flask import Flask, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

DATA = Path(os.environ.get("MUSICALLY_DATA", "data")); DATA.mkdir(parents=True, exist_ok=True)
MEDIA_HOST = os.environ.get("MEDIA_HOST", "media.vineapp.com")  # reuse the shared CDN
MEDIA_BASE = f"https://{MEDIA_HOST}"
POSTS_FILE = Path(os.environ.get("POSTS_FILE", Path(__file__).with_name("posts.json")))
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
    CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE, pw TEXT, session_key TEXT, nickname TEXT);
    CREATE TABLE IF NOT EXISTS posts(aweme_id INTEGER PRIMARY KEY, author_uid INT,
        desc TEXT, video_path TEXT, thumb_path TEXT, created REAL);
    """)
    c.commit(); c.close()


def ok(data=None):
    base = {"status_code": 0}
    if data:
        base.update(data)
    return jsonify(base)


def session_user():
    key = request.headers.get("x-ss-session") or request.values.get("session_key") or request.values.get("token")
    return db().execute("SELECT * FROM users WHERE session_key=?", (key,)).fetchone() if key else None


def make_author(row):
    return {
        "uid": str(row["uid"]), "unique_id": row["username"], "nickname": row["nickname"] or row["username"],
        "avatar_thumb": {"url_list": [f"{MEDIA_BASE}/avatars/default.jpg"]},
        "verified": False, "reviewed": True, "custom_verify": 0,
        "following_count": 0, "follower_count": 0, "total_favorited": 0,
    }


def make_aweme(row, author_row):
    vid, thumb = f"{MEDIA_BASE}/{row['video_path']}", f"{MEDIA_BASE}/{row['thumb_path']}"
    return {
        "aweme_id": str(row["aweme_id"]), "desc": row["desc"] or "",
        "create_time": int(row["created"] or time.time()),
        "author_user_id": str(row["author_uid"]), "author": make_author(author_row),
        "statistics": {"digg_count": 0, "comment_count": 0, "share_count": 0, "play_count": 0},
        "video": {
            "play_addr": {"uri": row["video_path"], "url_list": [vid]},
            "cover": {"url_list": [thumb]}, "duration": 15000, "status": 1,
        },
    }


def seed_rows():
    """Seed posts attributed to a synthetic uid 0 / username 'revived', like Vine's seed post."""
    if not POSTS_FILE.exists():
        return []
    fake_author = {"uid": 0, "username": "revived", "nickname": "musical.ly back"}
    return [(dict(p), fake_author) for p in json.loads(POSTS_FILE.read_text())]


def load_feed(author_uid=None):
    rows = db().execute("SELECT * FROM posts ORDER BY aweme_id DESC").fetchall()
    out = []
    for r in rows:
        if author_uid is not None and r["author_uid"] != author_uid:
            continue
        a = db().execute("SELECT * FROM users WHERE uid=?", (r["author_uid"],)).fetchone()
        out.append(make_aweme(r, a))
    if author_uid is None:
        for p, fake_author in seed_rows():
            out.append(make_aweme(
                {"aweme_id": p["id"], "desc": p.get("description", ""), "video_path": p["video_path"],
                 "thumb_path": p["thumb_path"], "created": p.get("created"), "author_uid": fake_author["uid"]},
                fake_author,
            ))
    return out


# ---------- confirmed against the reference server / real client strings ----------
@app.route("/passport/user/login/", methods=["GET", "POST"])
def login():
    name = (request.values.get("username") or request.values.get("mobile") or request.values.get("email") or "").strip()
    pw = request.values.get("password") or ""
    if not name or not pw:
        return jsonify({"status_code": 1, "message": "username and password required"})
    row = db().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    if row is None:  # dev convenience: first login creates the account, same as the Vine adapter
        db().execute("INSERT INTO users(username,pw,session_key,nickname) VALUES(?,?,?,?)",
                     (name, generate_password_hash(pw), secrets.token_hex(16), name))
        db().commit()
        row = db().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    elif not check_password_hash(row["pw"], pw):
        return jsonify({"status_code": 1, "message": "Incorrect password"})
    key = secrets.token_hex(16)
    db().execute("UPDATE users SET session_key=? WHERE uid=?", (key, row["uid"])); db().commit()
    return jsonify({"status_code": 0, "user_id": str(row["uid"]), "session_key": key})


@app.route("/aweme/v1/feed/")
@app.route("/aweme/v1/fresh/feed/")
def feed():
    return ok({"aweme_list": load_feed(), "cursor": 0, "has_more": 0})


@app.route("/aweme/v1/user/")
def user_endpoint():
    u = session_user()
    uid = request.args.get("user_id")
    row = db().execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone() if uid else u
    if row is None:
        return jsonify({"status_code": 1, "message": "not found"})
    count = db().execute("SELECT COUNT(*) c FROM posts WHERE author_uid=?", (row["uid"],)).fetchone()["c"]
    author = make_author(row)
    author["aweme_count"] = count
    return ok({"user": author})


@app.route("/aweme/v1/aweme/post/")
def user_posts():
    u = session_user()
    uid = request.args.get("user_id")
    target = int(uid) if uid else (u["uid"] if u else None)
    return ok({"aweme_list": load_feed(target), "cursor": 0, "has_more": 0})


@app.post("/aweme/v1/aweme/create/")
def create_post():
    """Not present in the reference server; modeled on Vine's /posts the same way.
    Client is expected to send {videoUrl: <upload key or URL>, description}."""
    u = session_user()
    if not u:
        return jsonify({"status_code": 1, "message": "login required"})
    j = request.get_json(silent=True) or request.values
    key = (j.get("videoUrl") or j.get("video_url") or "").strip()
    if not key:
        return jsonify({"status_code": 1, "message": "videoUrl required"})
    key = key.split(MEDIA_HOST + "/")[-1].lstrip("/")
    stem = key.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    aweme_id = time.time_ns() // 1000
    db().execute("INSERT INTO posts VALUES(?,?,?,?,?,?)",
                 (aweme_id, u["uid"], j.get("description", ""), key, f"thumbs/{stem}.jpg", time.time()))
    db().commit()
    return ok({"aweme_id": str(aweme_id)})


# ---------- confirmed from the reference server's shapes; behaviour kept as simple echoes ----------
@app.route("/aweme/v1/comment/digg/", methods=["POST"])
def digg_comment():
    return ok({"cid": request.form.get("cid"), "aweme_id": request.form.get("aweme_id")})


@app.route("/aweme/v1/comment/publish/", methods=["POST"])
def publish_comment():
    return ok({"aweme_id": request.form.get("aweme_id"), "text": request.form.get("text"),
               "comment_id": str(time.time_ns() // 1000)})


@app.route("/aweme/v1/comment/list/", methods=["GET"])
def comment_list():
    return ok({"comments": [], "cursor": 0, "has_more": 0})


@app.route("/aweme/v1/challenge/search/")
def challenge_search():
    kw = request.args.get("keyword", "")
    return ok({"challenge_list": [{"cid": "1", "cha_name": kw, "desc": "", "video_count": 0,
                                    "cover": {"url_list": [f"{MEDIA_BASE}/thumbs/default.jpg"]}}]})


@app.route("/aweme/v1/find/")
def discover_banners():
    return ok({"items": []})


@app.route("/effect/api/v3/effect/my", methods=["GET"])
def effect_my():
    return jsonify({"access_key": "", "device_id": request.args.get("device_id", ""),
                     "device_platform": "android", "region": "US", "sdk_version": "", "app_version": "",
                     "channel": "googleplay", "panel": "default"})


@app.route("/aweme/v1/aweme/stats/", methods=["POST"])
def aweme_stats():
    return jsonify(dict(request.form) or {})


# ---------- everything else: log it, return a harmless status_code 0 ----------
def log_hit():
    body = request.get_data(as_text=True)[:2000]
    with open(DATA / "unmatched.log", "a") as f:
        f.write(json.dumps({
            "t": time.time(), "method": request.method, "path": request.path,
            "query": request.query_string.decode(), "body": body,
            "session": request.headers.get("x-ss-session") or request.values.get("session_key"),
        }) + "\n")


@app.route("/", defaults={"p": ""}, methods=["GET", "POST", "PUT", "DELETE"])
@app.route("/<path:p>", methods=["GET", "POST", "PUT", "DELETE"])
def catch_all(p):
    log_hit()
    return jsonify({"status_code": 0})


init()
if __name__ == "__main__":
    from waitress import serve
    serve(app, host="0.0.0.0", port=9100)
