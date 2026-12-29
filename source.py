import hashlib
import time
import json
import re
import shutil
from urllib.parse import urlsplit, parse_qs, urljoin
import requests
import yaml
from bs4 import BeautifulSoup

from classify import classify, kind

from credentials import ALIASES, BASE, RED, Issue, SITES, effective, load


def canonical(host):
    return ALIASES.get((host or "").removeprefix("www."))


def normalize(value):
    value = value.strip()
    if canonical(value.lower().split("/")[0]):
        return "https://" + value
    return value


def parse(value):
    value = normalize(value)
    if re.fullmatch(r"[1-9]\d{0,14}", value):
        return int(value), None
    u = urlsplit(value)
    hit = re.match(r"^/models/([1-9]\d{0,14})(?:/|$)", u.path)
    if not canonical(u.hostname) or not hit:
        raise Issue("Enter a Civitai model URL or numeric model ID.")
    v = parse_qs(u.query).get("modelVersionId", [None])[0]
    if v and not v.isdecimal():
        raise Issue("Invalid version ID.")
    return int(hit[1]), int(v) if v else None


class TemporaryFailure(Issue):
    pass


def fetch(url, headers=None, *, timeout=(10, 90)):
    initial = urlsplit(url).hostname
    for hop in range(6):
        u = urlsplit(url)
        if (
            u.scheme != "https"
            or u.username
            or u.port not in (None, 443)
            or not (
                u.hostname in ("civitai.com", "civitai.red")
                or (u.hostname or "").endswith(
                    (
                        ".civitai.com",
                        ".civitai.net",
                        ".r2.cloudflarestorage.com",
                        ".civitai.red",
                    )
                )
            )
        ):
            raise Issue("Unsupported Civitai download host.")
        h = dict(headers or {})
        site = next(
            (k for k, base in SITES.items() if "https://" + u.netloc == base), None
        )
        if (
            site
            and u.hostname == initial
            and hop == 0
            and u.path.startswith(("/api/v1/", "/api/download/"))
        ):
            key = effective(load(), site)
            if key:
                h["Authorization"] = "Bearer " + key
        r = requests.get(
            url, headers=h, stream=True, allow_redirects=False, timeout=timeout
        )
        if r.is_redirect:
            url = urljoin(url, r.headers["Location"])
            r.close()
            continue
        if r.status_code in (401, 403):
            r.close()
            raise Issue(
                "Access denied. Check the Civitai API key and version permissions."
            )
        if r.status_code >= 400:
            r.close()
            error = (
                TemporaryFailure
                if r.status_code in (408, 500, 502, 503, 504, 520, 522, 524)
                else Issue
            )
            raise error(f"Civitai returned HTTP {r.status_code}.")
        return r
    raise Issue("Too many redirects.")


def data(path, base=BASE, progress=None):
    if base not in (BASE, RED):
        raise Issue("Invalid source")
    label = "Model metadata" if path.startswith("models/") else "Version metadata"
    for attempt in range(1, 4):
        if progress:
            progress(f"{label} · attempt {attempt}/3")
        try:
            with fetch(base + "/api/v1/" + path, timeout=(8, 30)) as r:
                if "json" not in r.headers.get("Content-Type", ""):
                    raise Issue("Expected Civitai metadata.")
                return r.json()
        except (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
            TemporaryFailure,
        ) as e:
            if attempt == 3:
                reason = str(e) if isinstance(e, TemporaryFailure) else type(e).__name__
                raise Issue(f"{label} failed after 3 attempts · {reason}") from e
            time.sleep(2 ** (attempt - 1))


def weights(v):
    return [f for f in v["files"] if f["type"] == "Model" or kind(f["type"])]


def inspect_model(value):
    mid, vid = parse(value)
    base = canonical(urlsplit(normalize(value)).hostname) or BASE
    m = data(f"models/{mid}", base)
    versions = []
    for v in m["modelVersions"]:
        files = weights(v)
        versions.append(
            dict(
                id=v["id"],
                name=v["name"],
                base=v.get("baseModel"),
                date=(v.get("publishedAt") or "")[:10],
                files=[
                    dict(
                        name=f["name"],
                        size=f.get("sizeKB", 0),
                        **classify(m["type"], f),
                    )
                    for f in files
                ],
                images=sum(
                    i.get("type", "image") == "image" for i in v.get("images", [])
                ),
            )
        )
    if vid and not any(v["id"] == vid for v in versions):
        raise Issue("Version unavailable for this model.")
    return dict(
        id=mid,
        name=m["name"],
        kind=m["type"],
        source=base,
        creator=(m.get("creator") or {}).get("username"),
        versions=versions,
        selected=vid,
        license=terms(m),
    )


def terms(m):
    return {
        k: v
        for k, v in m.items()
        if k.startswith("allow") or "license" in k.lower() or k == "permissions"
    }


def clean(obj):
    if isinstance(obj, dict):
        return {
            k: clean(v)
            for k, v in obj.items()
            if k.lower() not in ("token", "apikey", "authorization", "cookie")
        }
    if isinstance(obj, list):
        return [clean(i) for i in obj]
    if isinstance(obj, str):
        return re.sub(
            r'(?i)([?&](?:token|api_key|x-amz-signature|signature)=)[^&\s"<>]+',
            r"\1REDACTED",
            obj,
        )
    return obj


def save(path, obj):
    path.write_text(json.dumps(clean(obj), ensure_ascii=False, indent=2))


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(f, path, progress):
    sha = f.get("hashes", {}).get("SHA256", "").lower()
    if not re.fullmatch("[a-f0-9]{64}", sha):
        raise Issue("No SHA-256 published for this weight.")
    if path.exists() and digest(path) == sha:
        return sha
    part = path.with_suffix(path.suffix + ".part")
    start = part.stat().st_size if part.exists() else 0
    if start and digest(part) == sha:
        part.replace(path)
        return sha
    if (
        shutil.disk_usage(path.parent).free
        < (f.get("sizeKB") or 0) * 1024 - start + 1024**3
    ):
        raise Issue("Not enough free staging space.")
    with fetch(f["downloadUrl"], {"Range": f"bytes={start}-"} if start else {}) as r:
        if r.status_code == 206 and not r.headers.get("Content-Range", "").startswith(
            f"bytes {start}-"
        ):
            raise Issue("Invalid download range.")
        if r.status_code != 206:
            start = 0
        with part.open("ab" if start else "wb") as out:
            for chunk in r.iter_content(2**20):
                out.write(chunk)
                progress(f"Downloading {path.name} · {out.tell() / 2**20:.1f} MiB")
    if digest(part) != sha:
        part.unlink()
        raise Issue("Weight checksum mismatch. No upload made.")
    part.replace(path)
    return sha


def description(raw):
    soup = BeautifulSoup(raw or "", "html.parser")
    for tag in soup(["script", "style", "iframe", "img"]):
        tag.decompose()
    for tag in soup.find_all(["br", "p", "li", "div", "h1", "h2", "h3"]):
        tag.insert_after("\n")
    for tag in soup.find_all("li"):
        tag.insert_before("- ")
    return soup.get_text().replace("<", "&lt;").replace("![", "! [").strip()


def build(m, v, root, previews, progress, base=BASE):
    mid, vid = m["id"], v["id"]
    manifest = dict(
        modelId=mid,
        source=base,
        modelType=m["type"],
        baseModel=v.get("baseModel"),
        versionId=vid,
        publishedAt=v.get("publishedAt") or v.get("createdAt") or "",
        files=[],
        previews=[],
    )
    files = weights(v)
    if not files:
        raise Issue("No downloadable model weights found.")
    for f in files:
        name = re.sub("[^A-Za-z0-9_.-]", "_", f["name"]).strip(".")[:180]
        path = root / "weights" / f"{int(f['id'])}-{name}"
        path.parent.mkdir(exist_ok=True)
        progress("Requesting weight download")
        sha = download(f, path, progress)
        manifest["files"].append(
            dict(
                id=f["id"],
                name=f["name"],
                path=str(path.relative_to(root)),
                sha256=sha,
                bytes=path.stat().st_size,
                **classify(m["type"], f, path),
            )
        )
    if previews:
        for n, img in enumerate(v.get("images", []), 1):
            if img.get("type", "image") != "image":
                continue
            progress(f"Preview {n} of {len(v['images'])}")
            with fetch(img["url"]) as r:
                ext = {
                    "image/jpeg": "jpg",
                    "image/png": "png",
                    "image/webp": "webp",
                    "image/avif": "avif",
                    "image/gif": "gif",
                }.get(r.headers.get("Content-Type", "").split(";")[0])
                if not ext:
                    raise Issue("Unsupported preview. Retry without images.")
                path = root / "previews" / f"{n:03}.{ext}"
                path.parent.mkdir(exist_ok=True)
                with path.open("wb") as out:
                    for chunk in r.iter_content(65536):
                        if out.tell() + len(chunk) > 64 * 2**20:
                            raise Issue("Preview exceeds 64 MiB.")
                        out.write(chunk)
                save(path.with_suffix(".json"), img)
                manifest["previews"].append(str(path.relative_to(root)))
    save(root / "civitai.json", m)
    save(root / "version.json", v)
    save(root / "manifest.json", manifest)
    license_info = {"model": terms(m), "version": terms(v)}
    (root / "LICENSE.md").write_text(
        "# Civitai permissions at import\n\nSee the original descriptions for additional conditions. Missing fields do not grant permission.\n\n```json\n"
        + json.dumps(license_info, indent=2)
        + "\n```\n"
    )
    tags = ["civitai", m["type"], v.get("baseModel")] + (m.get("tags") or [])
    tags.extend(f["artifact"] for f in manifest["files"])
    front = yaml.safe_dump(
        dict(
            tags=list(dict.fromkeys(str(t).lower() for t in tags if t)),
            civitai_model_id=mid,
            civitai_version_id=vid,
        ),
        allow_unicode=True,
    )
    card = f"""---
{front}---
# {m["name"]} · {v["name"]}

By {(m.get("creator") or {}).get("username", "Unknown")} · [Civitai model {mid} / version {vid}]({base}/models/{mid}?modelVersionId={vid})

**{m["type"]}** · {v.get("baseModel", "")} · [License and usage](LICENSE.md)

**Trigger words**  {", ".join(v.get("trainedWords") or []) or "None listed"}

{description(m.get("description"))}

## Release notes

{description(v.get("description")) or "None provided."}

## Weights

"""
    for f in manifest["files"]:
        dest = (
            "models/" + f["comfyFolder"] + "/"
            if f["comfyFolder"]
            else "Review manually"
        )
        card += f"- [{f['name']}]({f['path']}) · {f['artifact']} ({f['evidence']}) · ComfyUI: `{dest}` · SHA-256 `{f['sha256']}`\n"
    for p in manifest["previews"]:
        card += f"\n![Preview]({p})\n"
    (root / "README.md").write_text(card)
    return manifest
