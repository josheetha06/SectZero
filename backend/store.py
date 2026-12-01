"""Where trainee sessions are kept.

- On your own computer: JSON files in data/sessions.
- Hosted (Vercel): an Upstash Redis database, because serverless functions can't keep files between requests.
  Vercel adds KV_REST_API_URL / KV_REST_API_TOKEN (or UPSTASH_REDIS_REST_URL / _TOKEN) when the database is connected.
- Hosted without a database: the function's /tmp folder, which works for a quick try but is wiped now and then.
"""
import json
import os
import tempfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
TTL = 30 * 24 * 3600  # hosted sessions expire after 30 days

_url = os.environ.get("KV_REST_API_URL") or os.environ.get("UPSTASH_REDIS_REST_URL")
_token = os.environ.get("KV_REST_API_TOKEN") or os.environ.get("UPSTASH_REDIS_REST_TOKEN")
HOSTED = bool(os.environ.get("VERCEL"))
REMOTE = bool(_url and _token)


def _redis(*cmd):
    r = httpx.post(_url, headers={"Authorization": f"Bearer {_token}"}, json=list(cmd), timeout=10)
    r.raise_for_status()
    return r.json().get("result")


def _folder() -> Path:
    d = ROOT / "data" / "sessions"
    try:
        d.mkdir(parents=True, exist_ok=True)
        if not HOSTED:
            return d
    except OSError:
        pass
    d = Path(tempfile.gettempdir()) / "sectorzero-sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


FOLDER = None if REMOTE else _folder()


def load(sid: str) -> dict | None:
    if REMOTE:
        raw = _redis("GET", f"sz:{sid}")
        return json.loads(raw) if raw else None
    p = FOLDER / f"{sid}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def save(st: dict):
    data = json.dumps(st)
    if REMOTE:
        _redis("SET", f"sz:{st['sid']}", data, "EX", TTL)
    else:
        (FOLDER / f"{st['sid']}.json").write_text(data, encoding="utf-8")


def cache_ok() -> bool:
    """An in-memory copy is only safe with one server process. Serverless may run several, so always re-read."""
    return not HOSTED
