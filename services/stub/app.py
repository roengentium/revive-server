"""Placeholder for Snapchat and Yik Yak: log every request, answer 200.
"""
import json, os, time
from pathlib import Path
from flask import Flask, jsonify, request

DATA = Path(os.environ.get("STUB_DATA", "data")); DATA.mkdir(parents=True, exist_ok=True)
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
    serve(app, host="0.0.0.0", port=int(os.environ["PORT"]))
