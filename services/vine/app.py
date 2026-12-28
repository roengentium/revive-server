"""Vine 5.14.0 API adapter (private revival).
Response shapes come from the decompiled client: envelope {"success","code","data"},
paged data {count,size,anchor,nextPage,previousPage,records}, post keys per VineParsers.parsePost.
Paths below are confirmed from the decompiled client (VineService, LinkBuilderUtil, *Action classes).
Response BODIES for like/comment/follow are best guesses; unknown requests are logged in full
(data/unmatched.log) so the real client tells us what is missing.
Hosts (from resources.arsc): api.vineapp.com, config.vineapp.com (/clientflags), media.vineapp.com, rtc.vineapp.com/ws
"""
import json, os, secrets, sqlite3, time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

DATA = Path(os.environ.get("VINE_DATA", "data")); DATA.mkdir(parents=True, exist_ok=True)
API_HOST = os.environ.get("API_HOST", "api.vineapp.com")
MEDIA_HOST = os.environ.get("MEDIA_HOST", "media.vineapp.com")
MEDIA_BASE = f"https://{MEDIA_HOST}"
POSTS_FILE = Path(os.environ.get("POSTS_FILE", "posts.json"))
app = Flask(__name__)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DATA / "vine.db"); g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def _close(_):
    d = g.pop("db", None)
    d and d.close()


def init():
    c = sqlite3.connect(DATA / "vine.db")
    c.executescript("""CREATE TABLE IF NOT EXISTS users(
        user_id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, pw TEXT, session_key TEXT);
        CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, user_id INT, username TEXT,
        description TEXT, video_path TEXT, thumb_path TEXT, created REAL);""")
    c.commit(); c.close()


def vine_date(ts=None):  # client parses yyyy-MM-dd'T'HH:mm:ss.SSSSSS
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")


def ok(data=None):
    return jsonify(success=True, code="", data=data if data is not None else {})


def err(msg, code=400):
    return jsonify(success=False, code=str(code), error=msg), code


def paged(records, anchor=None):
    return ok(dict(count=len(records), size=len(records), anchor=anchor,
                   nextPage=None, previousPage=None, records=records))


def make_post(p):
    """p: dict from posts.json -> post record in the shape VineParsers.parsePost reads."""
    vid, thumb = f"{MEDIA_BASE}/{p['video_path']}", f"{MEDIA_BASE}/{p['thumb_path']}"
    return {
        "postId": p["id"], "userId": p.get("user_id", 1), "username": p.get("username", "revived"),
        "avatarUrl": p.get("avatar", ""), "description": p.get("description", ""),
        "created": vine_date(p.get("created")), "thumbnailUrl": thumb,
        "videoUrl": vid, "videoLowURL": f"{MEDIA_BASE}/{p.get('low_path', p['video_path'])}",
        "videoUrls": [{"videoUrl": vid, "rate": 1.0, "format": "h264"}],
        "shareUrl": f"https://vine.co/v/{p['id']}", "entities": [], "tags": [],
        "likes": {"count": 0, "records": []}, "comments": {"count": 0, "records": []},
        "reposts": {"count": 0}, "loops": {"count": p.get("loops", 0), "velocity": 0.0, "onFire": 0},
        "liked": 0, "revined": 0, "private": 0, "explicitContent": 0, "verified": 0,
        "timelineItemId": p["id"], "type": "post",
    }


def load_posts(user_id=None):
    rows = db().execute("SELECT * FROM posts ORDER BY id DESC").fetchall()
    posts = [make_post(dict(r)) for r in rows if user_id in (None, r["user_id"])]
    if user_id is None and POSTS_FILE.exists():  # seed posts only show on global timelines
        posts += [make_post(p) for p in json.loads(POSTS_FILE.read_text())]
    return posts


def user_record(row):
    return {"userId": row["user_id"], "username": row["username"], "avatarUrl": "", "edition": "en",
            "followerCount": 0, "followingCount": 0, "postCount": 0, "likeCount": 0, "loopCount": 0,
            "authoredPostCount": 0, "private": 0, "verified": 0, "following": 0, "description": ""}


def session_user():
    key = request.headers.get("vine-session-id")
    return db().execute("SELECT * FROM users WHERE session_key=?", (key,)).fetchone() if key else None


# ---------- confirmed from APK ----------
@app.post("/users/authenticate")
def authenticate():
    f = request.form or request.get_json(silent=True) or {}
    name, pw = (f.get("username") or f.get("email") or "").strip(), f.get("password") or ""
    if not name or not pw:
        return err("username and password required")
    row = db().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    if row is None:  # dev convenience: first login creates the account
        db().execute("INSERT INTO users(username,pw,session_key) VALUES(?,?,?)",
                     (name, generate_password_hash(pw), secrets.token_hex(16))); db().commit()
        row = db().execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
    elif not check_password_hash(row["pw"], pw):
        return err("incorrect password", 403)
    key = secrets.token_hex(16)
    db().execute("UPDATE users SET session_key=? WHERE user_id=?", (key, row["user_id"])); db().commit()
    return ok({"userId": row["user_id"], "username": row["username"], "key": key,
               "edition": "en", "avatarUrl": ""})


def client_flags():
    return ok({"apiHost": API_HOST, "mediaHost": MEDIA_HOST, "rtcHost": API_HOST,
               "exploreHost": API_HOST, "explorePath": "/explore", "ttl_s": 3600,
               "prefetchEnabled": False, "scribeEnabled": False, "showLongform": False,
               "nuxHideChannelPicker": True, "nuxHideFriendsFinder": True, "nuxShowWelcomeFeed": False,
               "useDigitsForPhoneVerification": False, "androidSeamless": False})


# ---------- paths confirmed from the client; some response bodies still guessed ----------
@app.get("/clientflags")  # served on config.vineapp.com
def clientflags_route():
    return client_flags()


@app.get("/timelines/posts/<int:post_id>")
def timeline_single(post_id):
    return paged([p for p in load_posts() if p["postId"] == post_id])


@app.post("/posts")
def create_post():
    """Client sends JSON {videoUrl|videoWebmUrl: <X-Upload-Key>, description, ...}; expects data.postId."""
    u = session_user()
    if not u:
        return err("login required", 403)
    j = request.get_json(silent=True) or {}
    key = j.get("videoUrl") or j.get("videoWebmUrl")
    if not key:
        return err("videoUrl required")
    key = key.split(MEDIA_HOST + "/")[-1].lstrip("/")           # accept key or full URL
    stem = key.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    pid = time.time_ns() // 1000
    db().execute("INSERT INTO posts VALUES(?,?,?,?,?,?,?)",
                 (pid, u["user_id"], u["username"], j.get("description", ""), key, f"thumbs/{stem}.jpg", time.time()))
    db().commit()
    return ok({"postId": pid})


@app.get("/timelines/users/<int:uid>")
def timeline_user(uid):
    return paged(load_posts(uid))


@app.get("/timelines/<path:rest>")  # graph, popular, users/<id>[/likes], users/trending, tags/<t>, channels/<id>/<sort>, welcome
def timelines(rest):
    return paged(load_posts())


@app.get("/users/me")
def users_me():
    u = session_user()
    return ok(user_record(u)) if u else err("login required", 403)


@app.get("/users/profiles/<int:uid>")
@app.get("/users/<int:uid>")
def user_profile(uid):
    row = db().execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
    return ok(user_record(row)) if row else err("not found", 404)


@app.route("/posts/<int:post_id>/likes", methods=["POST", "DELETE"])
def likes(post_id):  # body shape of the like response is a guess
    return ok({"likeId": post_id}) if request.method == "POST" else ok()


@app.route("/posts/<int:post_id>/comments", methods=["GET", "POST"])
def comments(post_id):
    if request.method == "GET":
        return paged([])
    j = request.get_json(silent=True) or {}
    u = session_user()
    return ok({"commentId": int(time.time()), "comment": j.get("comment", ""),
               "created": vine_date(), "userId": u["user_id"] if u else 0,
               "username": u["username"] if u else "", "entities": []})


@app.route("/users/<int:uid>/followers", methods=["POST", "DELETE"])
def follow(uid):
    return ok()


# ---------- everything else: log it, return a harmless empty success ----------
def log_hit(tag):
    body = request.get_data(as_text=True)[:2000]
    with open(DATA / "unmatched.log", "a") as f:
        f.write(json.dumps({"t": vine_date(), "tag": tag, "method": request.method, "path": request.path,
                            "query": request.query_string.decode(), "body": body,
                            "x-vine-client": request.headers.get("X-Vine-Client"),
                            "session": request.headers.get("vine-session-id"),
                            "ctype": request.headers.get("Content-Type")}) + "\n")


@app.route("/", defaults={"p": ""}, methods=["GET", "POST", "PUT", "DELETE"])
@app.route("/<path:p>", methods=["GET", "POST", "PUT", "DELETE"])
def catch_all(p):
    log_hit("unmatched")
    if "flags" in p.lower() or "config" in p.lower():
        return client_flags()
    return paged([])


init()
if __name__ == "__main__":
    from waitress import serve
    serve(app, host="0.0.0.0", port=9000)
