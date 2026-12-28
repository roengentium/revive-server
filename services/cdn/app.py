"""Minimal private CDN: content-addressed blobs + per-host URL aliases + ffmpeg profiles."""
import hashlib, logging, mimetypes, os, shutil, sqlite3, subprocess, tempfile, threading
from pathlib import Path

import yaml
from flask import Flask, abort, g, jsonify, request, send_file

DATA = Path(os.environ.get("CDN_DATA", "data"))
BLOBS = DATA / "blobs"
DB_PATH = DATA / "cdn.db"
TOKEN = os.environ.get("INTERNAL_TOKEN", "change-me")
PROFILES = yaml.safe_load(Path(__file__).with_name("profiles.yaml").read_text())

BLOBS.mkdir(parents=True, exist_ok=True)
logging.basicConfig(filename=DATA / "requests.log", level=logging.INFO,
                    format="%(asctime)s %(message)s")
app = Flask(__name__)


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()


def init_db():
    c = sqlite3.connect(DB_PATH)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS blobs(sha256 TEXT PRIMARY KEY, size INT, mime TEXT);
    CREATE TABLE IF NOT EXISTS aliases(host TEXT, path TEXT, sha256 TEXT,
                                       PRIMARY KEY(host, path));
    CREATE TABLE IF NOT EXISTS variants(src TEXT, profile TEXT, sha256 TEXT,
                                        PRIMARY KEY(src, profile));
    """)
    c.commit(); c.close()


def blob_path(sha):
    return BLOBS / sha[:2] / sha[2:4] / sha


def store_bytes_file(src_path, mime, conn):
    """Hash a file, move it into content-addressed storage, record it."""
    h = hashlib.sha256()
    with open(src_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    sha = h.hexdigest()
    dest = blob_path(sha)
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src_path, dest)
    else:
        os.unlink(src_path)
    conn.execute("INSERT OR IGNORE INTO blobs VALUES(?,?,?)", (sha, dest.stat().st_size, mime))
    conn.commit()
    return sha


def require_token():
    if request.headers.get("X-Internal-Token") != TOKEN:
        abort(403)


@app.post("/internal/upload")
def upload():
    require_token()
    f = request.files.get("file")
    if not f:
        abort(400, "multipart field 'file' required")
    tmp = tempfile.NamedTemporaryFile(delete=False, dir=DATA)
    f.save(tmp.name); tmp.close()
    sha = store_bytes_file(tmp.name, f.mimetype or "application/octet-stream", db())
    host, path = request.form.get("host"), request.form.get("path")
    if host and path:
        db().execute("INSERT OR REPLACE INTO aliases VALUES(?,?,?)", (host, "/" + path.lstrip("/"), sha))
        db().commit()
    return jsonify(sha256=sha)


@app.post("/internal/alias")
def alias():
    require_token()
    j = request.get_json(force=True)
    db().execute("INSERT OR REPLACE INTO aliases VALUES(?,?,?)",
                 (j.get("host", "*"), "/" + j["path"].lstrip("/"), j["sha256"]))
    db().commit()
    return jsonify(ok=True)


def run_transcode(sha, profile, alias=None):
    p = PROFILES[profile]
    out = tempfile.NamedTemporaryFile(delete=False, dir=DATA, suffix="." + p["ext"])
    out.close()
    cmd = ["ffmpeg", "-y", "-i", str(blob_path(sha)), *p["args"], out.name]
    r = subprocess.run(cmd, capture_output=True)
    conn = sqlite3.connect(DB_PATH)
    if r.returncode == 0:
        new = store_bytes_file(out.name, p["mime"], conn)
        conn.execute("INSERT OR REPLACE INTO variants VALUES(?,?,?)", (sha, profile, new))
        if alias:
            conn.execute("INSERT OR REPLACE INTO aliases VALUES(?,?,?)", (alias[0], alias[1], new))
        conn.commit()
    else:
        logging.error("ffmpeg failed for %s/%s: %s", sha, profile, r.stderr[-500:])
        os.unlink(out.name)
    conn.close()


@app.post("/internal/transcode")
def transcode():
    require_token()
    j = request.get_json(force=True)
    if j["profile"] not in PROFILES:
        abort(400, "unknown profile")
    threading.Thread(target=run_transcode, args=(j["sha256"], j["profile"]), daemon=True).start()
    return jsonify(accepted=True), 202


@app.put("/upload/<kind>/<path:name>")
def media_put(kind, name):
    """Vine client uploads: PUT /upload/{videos|thumbs|avatars}/<file>. Reply 200 + X-Upload-Key."""
    if kind not in ("videos", "thumbs", "avatars"):
        abort(400)
    tmp = tempfile.NamedTemporaryFile(delete=False, dir=DATA)
    with tmp:
        shutil.copyfileobj(request.stream, tmp, 1 << 20)
    mime = request.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
    sha = store_bytes_file(tmp.name, mime, db())
    host = request.host.split(":")[0]
    db().execute("INSERT OR REPLACE INTO aliases VALUES(?,?,?)", (host, f"/{kind}/{name}", sha))
    db().commit()
    if kind == "videos":  # auto-thumbnail, served at /thumbs/<stem>.jpg
        stem = name.rsplit(".", 1)[0]
        threading.Thread(target=run_transcode, args=(sha, "thumb_jpg"),
                         kwargs={"alias": (host, f"/thumbs/{stem}.jpg")}, daemon=True).start()
    resp = jsonify(ok=True)
    resp.headers["X-Upload-Key"] = f"{kind}/{name}"
    return resp


@app.get("/internal/variant/<sha>/<profile>")
def variant(sha, profile):
    require_token()
    row = db().execute("SELECT sha256 FROM variants WHERE src=? AND profile=?", (sha, profile)).fetchone()
    if not row:
        abort(404)
    return jsonify(sha256=row["sha256"])


@app.get("/", defaults={"p": ""})
@app.get("/<path:p>")
def serve(p):
    host = request.host.split(":")[0]
    path = "/" + p
    logging.info("host=%s path=%s ua=%r platform=%s range=%s", host, path,
                 request.headers.get("User-Agent"), request.args.get("platform"),
                 request.headers.get("Range"))
    row = (db().execute("SELECT sha256 FROM aliases WHERE host=? AND path=?", (host, path)).fetchone()
           or db().execute("SELECT sha256 FROM aliases WHERE host='*' AND path=?", (path,)).fetchone())
    if not row:
        abort(404)
    sha = row["sha256"]
    mime = db().execute("SELECT mime FROM blobs WHERE sha256=?", (sha,)).fetchone()["mime"]
    return send_file(blob_path(sha), mimetype=mime, conditional=True, etag=sha, max_age=3600)


init_db()
if __name__ == "__main__":
    from waitress import serve as wserve
    wserve(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
