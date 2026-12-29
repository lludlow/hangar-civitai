import os
import secrets
from urllib.parse import urlsplit
import sqlite3
import threading
import time
import shutil
import re
from pathlib import Path
from contextlib import closing
from flask import Flask, request, jsonify, render_template_string

os.environ["HF_ENDPOINT"] = os.environ["HANGAR"].rstrip("/")
from transport import HangarSession
from huggingface_hub import (
    configure_http_backend,
    HfApi,
    CommitOperationAdd,
    CommitOperationDelete,
)
from huggingface_hub.utils import RepositoryNotFoundError
from waitress import serve
import requests
from classify import summary
from credentials import configure, flags, load
from source import BASE, RED, Issue, inspect_model, data, build

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32768


def site_url(value):
    value = value.rstrip("/")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected an HTTP(S) origin without a path or credentials")
    return value


def secret(name, default_path=None):
    path = os.getenv(name + "_FILE", default_path)
    return (
        os.environ[name].strip()
        if os.getenv(name)
        else (Path(path).read_text().strip() if path else "")
    )


hub = site_url(os.environ["HANGAR"])
public_url = site_url(os.getenv("HANGAR_PUBLIC_URL") or hub)
owner = os.getenv("OWNER")
namespace = os.environ.get("HANGAR_NAMESPACE", "civitai" if owner else "")
if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", namespace):
    raise ValueError("Invalid HANGAR_NAMESPACE")
origin = site_url(os.environ["ORIGIN"])
token = secret("HANGAR_TOKEN", "/run/hangar")
password = secret("IMPORTER_PASSWORD")
if not token or (not password and not owner):
    raise ValueError("Missing Hangar token or importer authentication")
configure_http_backend(backend_factory=lambda: HangarSession(hub))
api = HfApi(endpoint=hub, token=token)
headers = {"Authorization": "Bearer " + token}


def sql(stmt, *params):
    with closing(sqlite3.connect("/state/jobs.db", timeout=15)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute(stmt, params)]
        db.commit()
        return rows


def setup():
    sql("""CREATE TABLE IF NOT EXISTS jobs(
    id INTEGER PRIMARY KEY, mid INTEGER, vid INTEGER UNIQUE, name TEXT,
    images INTEGER, status TEXT, detail TEXT, repo TEXT, sha TEXT)""")
    columns = {r["name"] for r in sql("PRAGMA table_info(jobs)")}
    for col in ("source", "classification", "architecture"):
        if col not in columns:
            sql(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")
    sql("UPDATE jobs SET status='queued',detail='Resuming' WHERE status='running'")


@app.before_request
def protect():
    if request.path == "/health":
        return
    if request.host != origin.split("//")[1]:
        return "Invalid host", 403
    if request.method == "POST" and (
        request.headers.get("Origin") != origin or not request.is_json
    ):
        return "Invalid origin", 403
    if password:
        auth = request.authorization
        if (
            auth
            and auth.type == "basic"
            and auth.username == "admin"
            and secrets.compare_digest(
                (auth.password or "").encode(), password.encode()
            )
        ):
            return
        return (
            jsonify(error="Sign in to the importer."),
            401,
            {"WWW-Authenticate": 'Basic realm="Hangar Civitai", charset="UTF-8"'},
        )
    if request.path in ("/", "/settings"):
        return
    cookie = request.cookies.get("hangar_session")
    if cookie:
        r = requests.get(
            hub + "/api/hangar/v1/me", cookies={"hangar_session": cookie}, timeout=8
        )
        if r.ok and (r.json().get("is_admin") or r.json().get("username") == owner):
            return
    return jsonify(error="Sign in to Hangar first."), 401


@app.after_request
def secure(r):
    r.headers["Cache-Control"] = "no-store"
    r.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    )
    return r


@app.get("/settings")
@app.get("/")
def home():
    return render_template_string(
        Path(app.root_path, "index.html").read_text(), public_url=public_url
    )


@app.get("/health")
def health():
    return {"ok": thread.is_alive()}, 200 if thread.is_alive() else 503


@app.get("/api/jobs")
def jobs():
    return dict(
        jobs=sql("SELECT * FROM jobs ORDER BY id DESC"),
        hub=public_url,
        settings=flags(load()),
    )


@app.post("/api/settings/test")
def test_connection():
    return configure(request.json, False)


@app.post("/api/settings/save")
def save_settings():
    return configure(request.json, True)


@app.errorhandler(Issue)
def error(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(requests.RequestException)
def unavailable(e):
    return jsonify(
        error="Connection failed. Check Hangar and Civitai availability."
    ), 502


@app.post("/api/inspect")
def inspect():
    return inspect_model(request.json["value"])


@app.post("/api/queue")
def queue():
    mid = int(request.json["mid"])
    ids = request.json["ids"]
    if not ids or len(ids) > 200:
        raise Issue("Select 1 to 200 versions.")
    base = request.json.get("source", BASE)
    if base not in (BASE, RED):
        raise Issue("Invalid source")
    m = inspect_model(f"{base}/models/{mid}")
    versions = [v for v in m["versions"] if v["id"] in ids and v["files"]]
    if len(versions) != len(set(ids)):
        raise Issue("Check selected versions.")
    for v in sorted(versions, key=lambda v: v["date"]):
        sql(
            "INSERT OR IGNORE INTO jobs(mid,vid,name,images,source,classification,architecture,status,detail) VALUES(?,?,?,?,?,?,?,'queued','Waiting')",
            mid,
            v["id"],
            m["name"] + " · " + v["name"],
            bool(request.json["images"]),
            base,
            summary(v["files"]),
            v["base"],
        )
    return jobs()


@app.post("/api/retry")
def retry():
    sql(
        "UPDATE jobs SET status='queued',detail='Retrying',images=? WHERE id=? AND status='failed'",
        bool(request.json["images"]),
        int(request.json["id"]),
    )
    return jobs()


def upload(repo, tag, root, manifest):
    info = api.repo_info(repo)
    if not info.private:
        raise Issue("Refusing to upload to a public repository.")
    branch = "main"
    if info.sha and any(f.rfilename != ".gitattributes" for f in info.siblings or []):
        if "manifest.json" not in [f.rfilename for f in info.siblings]:
            raise Issue("Unexpected repository contents.")
        prev = requests.get(
            f"{hub}/{repo}/resolve/{info.sha}/manifest.json",
            headers=headers,
            timeout=30,
        )
        prev.raise_for_status()
        if prev.json().get("modelId") != manifest["modelId"]:
            raise Issue("Different model already uses this repository.")
        if prev.json() == manifest:
            api.create_tag(repo, tag=tag, revision=info.sha)
            return info.sha
        if prev.json()["publishedAt"] > manifest["publishedAt"]:
            branch = "archive-" + tag
            api.create_branch(repo, branch=branch, exist_ok=True)
            info = api.repo_info(repo, revision=branch)
    names = ["README.md", "LICENSE.md", "civitai.json", "version.json", "manifest.json"]
    names.extend(f["path"] for f in manifest["files"])
    for image in manifest["previews"]:
        names.extend([image, str(Path(image).with_suffix(".json"))])
    paths = {name: root / name for name in names}
    ops = [
        CommitOperationAdd(path_in_repo=k, path_or_fileobj=str(p))
        for k, p in paths.items()
    ]
    for item in info.siblings or []:
        name = item.rfilename
        if name not in paths and name.startswith(("previews/", "weights/")):
            ops.append(CommitOperationDelete(path_in_repo=name))
    result = api.create_commit(
        repo,
        operations=ops,
        revision=branch,
        parent_commit=info.sha or None,
        commit_message=f"Import {tag}",
    )
    api.create_tag(repo, tag=tag, revision=result.oid)
    return result.oid


def run(j):
    mid, vid = j["mid"], j["vid"]

    def progress(detail):
        if detail.startswith("Downloading") and time.monotonic() - progress.last < 1:
            return
        progress.last = time.monotonic()
        sql("UPDATE jobs SET detail=? WHERE id=?", detail, j["id"])

    progress.last = 0
    base = j["source"] or BASE
    m = data(f"models/{mid}", base, progress)
    v = data(f"model-versions/{vid}", base, progress)
    if m["id"] != mid or v["id"] != vid or v["modelId"] != mid:
        raise Issue("Source ID mismatch.")
    slug = (
        re.sub("[^a-z0-9]+", "-", m["name"].lower()).strip("-")[:60].rstrip("-")
        or "model"
    )
    known = sql("SELECT repo FROM jobs WHERE mid=? AND repo IS NOT NULL LIMIT 1", mid)
    repo = (known[0]["repo"] if known else None) or f"{namespace}/{mid}-{slug}"
    sql("UPDATE jobs SET repo=? WHERE mid=?", repo, mid)
    tag = f"civitai-{vid}"
    root = Path("/stage") / str(vid)
    progress("Checking Hangar revisions")
    try:
        refs = api.list_repo_refs(repo)
    except RepositoryNotFoundError:
        refs = None
    sha = (
        next((t.target_commit for t in refs.tags if t.name == tag), None)
        if refs
        else None
    )
    if not sha:
        root.mkdir(exist_ok=True)
        if (root / "previews").exists():
            shutil.rmtree(root / "previews")
        manifest = build(m, v, root, j["images"], progress, base)
        sql(
            "UPDATE jobs SET classification=?,architecture=? WHERE id=?",
            summary(manifest["files"]),
            v.get("baseModel"),
            j["id"],
        )
        allowed = {f["path"] for f in manifest["files"]}
        for p in (root / "weights").iterdir():
            if str(p.relative_to(root)) not in allowed:
                p.unlink()
        progress("Uploading to Hangar")
        api.create_repo(repo, private=True, exist_ok=True)
        sha = upload(repo, tag, root, manifest)
    progress("Verifying revision")
    if api.repo_info(repo, revision=tag).sha != sha:
        raise Issue("Tag verification failed.")
    if root.exists():
        shutil.rmtree(root)
    sql("UPDATE jobs SET status='done',detail=?,sha=? WHERE id=?", tag, sha, j["id"])


def worker():
    while True:
        rows = sql("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1")
        if not rows:
            time.sleep(1)
            continue
        j = rows[0]
        sql("UPDATE jobs SET status='running' WHERE id=?", j["id"])
        try:
            run(j)
        except Exception as e:
            cause = e
            while cause.__cause__ and getattr(cause, "response", None) is None:
                cause = cause.__cause__
            code = getattr(getattr(cause, "response", None), "status_code", None)
            stage = sql("SELECT detail FROM jobs WHERE id=?", j["id"])[0]["detail"]
            detail = (
                str(e)
                if isinstance(e, Issue)
                else f"{stage} · {type(cause).__name__} {code or ''}".strip()
            )
            print("Job", j["id"], detail, flush=True)
            sql("UPDATE jobs SET status='failed',detail=? WHERE id=?", detail, j["id"])


if __name__ == "__main__":
    setup()
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    serve(app, host="0.0.0.0", port=8080, threads=6)
