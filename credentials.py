"""Account keys for the two canonical Civitai API hosts."""

import json
import os
from pathlib import Path
import re
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

import requests

KEYFILE = Path("/run/civitai-keys/accounts.json")
LOCK = threading.Lock()
BASE = "https://civitai.com"
RED = "https://civitai.red"
SITES = {"main": BASE, "red": RED}
ALIASES = {
    **dict.fromkeys(
        ("civitai.com", "civit.ai", "civitai.green", "civit.green", "civitai.tech"),
        BASE,
    ),
    **dict.fromkeys(
        ("civitai.red", "civit.red", "civitaired.com", "civitai.blue", "civit.blue"),
        RED,
    ),
}


class Issue(Exception):
    pass


def load():
    try:
        return json.loads(KEYFILE.read_text())
    except FileNotFoundError:
        return {"main": "", "red": "", "shared": True}


def effective(config, site):
    return config["main" if config["shared"] else site]


def flags(config):
    return dict(
        shared=config["shared"], **{k: bool(effective(config, k)) for k in SITES}
    )


def store(config):
    with tempfile.NamedTemporaryFile(mode="w", dir=KEYFILE.parent, delete=False) as f:
        path = Path(f.name)
        try:
            json.dump(config, f)
            f.flush()
            os.fsync(f.fileno())
            path.replace(KEYFILE)
        finally:
            path.unlink(missing_ok=True)


def probe(site, key):
    url = SITES[site] + ("/api/v1/me" if key else "/api/v1/models?limit=1")
    try:
        with requests.get(
            url,
            headers={"Authorization": "Bearer " + key} if key else {},
            timeout=(5, 12),
            allow_redirects=False,
        ) as r:
            if r.status_code == 401:
                return "Key rejected" if key else "Sign-in required"
            if r.status_code == 403:
                return "Access denied"
            if r.status_code == 429:
                return "Rate limited"
            if r.status_code != 200:
                return f"HTTP {r.status_code}"
            obj = r.json()
            if isinstance(obj, dict):
                if key and obj.get("id") and obj.get("username"):
                    return "Authenticated"
                if not key and isinstance(obj.get("items"), list):
                    return "Public access"
            return "Unexpected API response"
    except (requests.RequestException, ValueError):
        return "Connection or response error"


def configure(body, save):
    if not isinstance(body, dict) or type(body.get("shared")) is not bool:
        raise Issue("Select a key mode.")
    with LOCK:
        current = load()
        candidate = {"shared": body["shared"]}
        changed = []
        for site in SITES:
            if site == "red" and candidate["shared"]:
                candidate[site] = ""
                continue
            value = body.get(site, "")
            if not isinstance(value, str) or not re.fullmatch(
                r"[!-~]{0,512}", value.strip()
            ):
                raise Issue("Invalid key format.")
            candidate[site] = (
                ""
                if body.get("clear_" + site) is True
                else value.strip() or current[site]
            )
        for site in SITES:
            if effective(candidate, site) and effective(candidate, site) != effective(
                current, site
            ):
                changed.append(site)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = dict(
                zip(SITES, pool.map(lambda k: probe(k, effective(candidate, k)), SITES))
            )
        valid = all(results[k] == "Authenticated" for k in changed)
        if save and valid:
            store(candidate)
        return {
            "results": results,
            "saved": save and valid,
            "settings": flags(candidate if save and valid else current),
        }
