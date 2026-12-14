"""Yik Yak 3.2.2 adapter - PLACEHOLDER.
Nothing confirmed yet beyond the hosts themselves: every request is logged in
full and answered with a harmless 200, so this just exists to let the
TLS/discovery test run first. Real endpoints get built once real traffic
(no pinning found in this build, so this should "just work" at the TLS
layer) shows us what the client actually calls and expects back.
"""
import json, os, time
from pathlib import Path
from flask import Flask, jsonify, request

DATA = Path(os.environ.get("YIKYAK_DATA", "data")); DATA.mkdir(parents=True, exist_ok=True)
app = Flask(__name__)


def log_hit():
    body = request.get_data(as_text=True)[:2000]
    with open(DATA / "unmatched.log", "a") as f:
        f.write(json.dumps({"t": time.time(), "method": request.method, "path": request.path,
                            "query": request.query_string.decode(), "body": body,
                            "headers": dict(request.headers)}) + "\n")


@app.route("/", defaults={"p": ""}, methods=["GET", "POST", "PUT", "DELETE"])
@app.route("/<path:p>", methods=["GET", "POST", "PUT", "DELETE"])
def catch_all(p):
    log_hit()
    return jsonify({"logged": True})


if __name__ == "__main__":
    from waitress import serve
    serve(app, host="0.0.0.0", port=9400)
