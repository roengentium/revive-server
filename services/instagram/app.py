"""Instagram 6.24.0 (mid-2015) API adapter (private revival).
Endpoints confirmed against this exact build's dex strings (path fragments
are built at runtime from constants like "media/%s/" + "like/", so we match
on the assembled path, not a single literal). Login and every signed request
use Instagram's HMAC-signed-body scheme (signed_body=<sig>.<json>) -- we never
verify the signature, same principle as not checking Vine's password or
musical.ly's "as"/"cp"/"mas" params, since we control the server. We just
base64/url-decode the JSON half and read whatever fields we need.
No certificate pinning was found anywhere in this build (plain Apache
HttpClient, targetSdk 19, no Network Security Config possible at that API
level) -- this is expected to work with an installed CA and zero APK patching,
unlike Vine. Unmatched requests are logged in full (data/unmatched.log).
"""
import json, os, secrets, sqlite3, time
from pathlib import Path
from urllib.parse import unquote

from flask import Flask, g, jsonify, request

DATA = Path(os.environ.get("INSTAGRAM_DATA", "data")); DATA.mkdir(parents=True, exist_ok=True)
MEDIA_HOST = os.environ.get("MEDIA_HOST", "media.vineapp.com")  # reuse the shared CDN
MEDIA_BASE = f"https://{MEDIA_HOST}"
POSTS_FILE = Path(os.environ.get("POSTS_FILE", Path(__file__).with_name("posts.json")))
app = Flask(__name__)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DATA / "instagram.db"); g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def _close(_):
    d = g.pop("db", None)
    d and d.close()


def init():
    c = sqlite3.connect(DATA / "instagram.db")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(pk INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE, session_key TEXT, full_name TEXT);
    CREATE TABLE IF NOT EXISTS posts(media_id INTEGER PRIMARY KEY, author_pk INT,
        caption TEXT, video_path TEXT, thumb_path TEXT, created REAL);
    """)
    c.commit(); c.close()


def parse_signed_body():
    """signed_body=<hmac-hex>.<urlencoded-json>, form-encoded. We only ever
    read the JSON half; the signature is never checked."""
    raw = request.form.get("signed_body") or request.values.get("signed_body", "")
    if "." not in raw:
        return {}
    try:
        return json.loads(unquote(raw.split(".", 1)[1]))
    except Exception:
        return {}


def session_user():
    key = request.cookies.get("sessionid") or request.headers.get("Cookie", "")
    if "sessionid=" in key:
        key = key.split("sessionid=", 1)[1].split(";", 1)[0]
    elif not request.cookies.get("sessionid"):
        key = request.headers.get("x-ig-session", "")
    return db().execute("SELECT * FROM users WHERE session_key=?", (key,)).fetchone() if key else None


def make_user(row):
    return {
        "pk": row["pk"], "username": row["username"], "full_name": row["full_name"] or "",
        "profile_pic_url": f"{MEDIA_BASE}/avatars/default.jpg", "is_private": False,
        "is_verified": False, "has_anonymous_profile_picture": False,
        "friendship_status": {"following": False, "followed_by": False},
    }


def make_item(row, author_row):
    vid, thumb = f"{MEDIA_BASE}/{row['video_path']}", f"{MEDIA_BASE}/{row['thumb_path']}"
    return {
        "id": f"{row['media_id']}_{author_row['pk']}", "pk": row["media_id"],
        "taken_at": int(row["created"] or time.time()), "media_type": 2,  # 2 = video
        "caption": {"text": row["caption"] or ""} if row["caption"] else None,
        "user": make_user(author_row),
        "video_versions": [{"url": vid, "width": 720, "height": 1280}],
        "image_versions2": {"candidates": [{"url": thumb, "width": 720, "height": 1280}]},
        "like_count": 0, "comment_count": 0,
    }


def seed_rows():
    if not POSTS_FILE.exists():
        return []
    fake_author = {"pk": 0, "username": "revived", "full_name": "Instagram back"}
    return [(dict(p), fake_author) for p in json.loads(POSTS_FILE.read_text())]


def load_feed(author_pk=None):
    rows = db().execute("SELECT * FROM posts ORDER BY media_id DESC").fetchall()
    out = []
    for r in rows:
        if author_pk is not None and r["author_pk"] != author_pk:
            continue
        a = db().execute("SELECT * FROM users WHERE pk=?", (r["author_pk"],)).fetchone()
        out.append(make_item(r, a))
    if author_pk is None:
        for p, fake_author in seed_rows():
            out.append(make_item(
                {"media_id": p["id"], "caption": p.get("description", ""), "video_path": p["video_path"],
                 "thumb_path": p["thumb_path"], "created": p.get("created")},
                fake_author,
            ))
    return out


# ---------- confirmed against this build's own dex strings ----------
@app.post("/api/v1/accounts/login/")
def login():
    body = parse_signed_body()
    username = (body.get("username") or "").strip()
    if not username:
        return jsonify({"status": "fail", "message": "username required"}), 400
    row = db().execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if row is None:
        db().execute("INSERT INTO users(username,session_key,full_name) VALUES(?,?,?)",
                     (username, secrets.token_hex(16), username))
        db().commit()
        row = db().execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    key = secrets.token_hex(16)
    db().execute("UPDATE users SET session_key=? WHERE pk=?", (key, row["pk"])); db().commit()
    resp = jsonify({"logged_in_user": make_user(row), "status": "ok"})
    resp.set_cookie("sessionid", key)
    return resp


@app.get("/api/v1/feed/timeline/")
@app.get("/api/v1/feed/timeline")
def timeline():
    return jsonify({"items": load_feed(), "num_results": len(load_feed()), "more_available": False,
                     "status": "ok"})


@app.get("/api/v1/feed/user/<int:pk>/")
def user_feed(pk):
    items = load_feed(pk)
    return jsonify({"items": items, "num_results": len(items), "more_available": False, "status": "ok"})


@app.post("/api/v1/media/configure/")
def create_post():
    """Not a literal string in this build (upload flow wasn't fully traced),
    modeled on Vine's /posts the same way: client sends an upload key/path
    plus a caption. Real client may expect a different request shape;
    unmatched.log will show the truth once a real client is tested."""
    u = session_user()
    if not u:
        return jsonify({"status": "fail", "message": "login_required"}), 400
    body = parse_signed_body() or request.values
    key = (body.get("videoUrl") or body.get("upload_id") or "").strip()
    if not key:
        return jsonify({"status": "fail", "message": "upload_id required"}), 400
    key = key.split(MEDIA_HOST + "/")[-1].lstrip("/")
    stem = key.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    media_id = time.time_ns() // 1000
    db().execute("INSERT INTO posts VALUES(?,?,?,?,?,?)",
                 (media_id, u["pk"], body.get("caption", ""), key, f"thumbs/{stem}.jpg", time.time()))
    db().commit()
    return jsonify({"media": make_item(
        {"media_id": media_id, "caption": body.get("caption", ""), "video_path": key,
         "thumb_path": f"thumbs/{stem}.jpg", "created": time.time()}, u), "status": "ok"})


@app.post("/api/v1/media/<int:media_id>/like/")
def like(media_id):
    return jsonify({"status": "ok"})


@app.post("/api/v1/media/<int:media_id>/unlike/")
def unlike(media_id):
    return jsonify({"status": "ok"})


@app.get("/api/v1/media/<int:media_id>/comments/")
def comments_list(media_id):
    return jsonify({"comments": [], "comment_count": 0, "status": "ok"})


@app.post("/api/v1/media/<int:media_id>/comment/")
def comment_post(media_id):
    body = parse_signed_body() or request.values
    return jsonify({"comment": {"pk": time.time_ns() // 1000, "text": body.get("comment_text", "")},
                     "status": "ok"})


@app.post("/api/v1/friendships/create/<int:pk>/")
def follow(pk):
    return jsonify({"friendship_status": {"following": True}, "status": "ok"})


@app.post("/api/v1/friendships/destroy/<int:pk>/")
def unfollow(pk):
    return jsonify({"friendship_status": {"following": False}, "status": "ok"})


# ---------- everything else: log it, return a harmless ok ----------
def log_hit():
    body = request.get_data(as_text=True)[:2000]
    with open(DATA / "unmatched.log", "a") as f:
        f.write(json.dumps({"t": time.time(), "method": request.method, "path": request.path,
                            "query": request.query_string.decode(), "body": body}) + "\n")


@app.route("/", defaults={"p": ""}, methods=["GET", "POST", "PUT", "DELETE"])
@app.route("/<path:p>", methods=["GET", "POST", "PUT", "DELETE"])
def catch_all(p):
    log_hit()
    return jsonify({"status": "ok"})


init()
if __name__ == "__main__":
    from waitress import serve
    serve(app, host="0.0.0.0", port=9300)
