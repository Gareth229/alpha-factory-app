"""BRAIN HTTP API client (plus an offline MockBrain with the same interface).

Endpoints from the official BRAIN API doc: /authentication (incl. biometrics
persona flow), /simulations (single + multi, REGULAR and SUPER), /alphas/<id>, recordsets,
/users/<id>/activities/diversity, /data-fields, OPTIONS /simulations.

Endpoints NOT in the official doc, taken from WorldQuant's ACE library usage and
public client code: /alphas/<id>/check, /alphas/<id>/correlations/{prod,self},
/alphas/<id>/submit, /operators, /data-sets, /users/self, /simulations/super-selection
(SuperAlpha selection preview, as WorldQuant's ace_lib calls it). They are used only
on demand (buttons), never in the simulation loop.
"""
from __future__ import annotations

import hashlib
import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urljoin

import requests

from .config import API_URL, DATA_DIR, KEYRING_SERVICE


class NeedsBiometrics(Exception):
    def __init__(self, url: str):
        super().__init__(f"Biometric sign-in required: {url}")
        self.url = url


class NotSignedIn(Exception):
    pass


class BrainError(Exception):
    def __init__(self, msg: str, status: int | None = None, body: Any = None):
        super().__init__(msg)
        self.status = status
        self.body = body


# ---------------------------------------------------------------------------
# credentials (Windows Credential Manager / macOS Keychain via keyring)
# ---------------------------------------------------------------------------
def save_credentials(email: str, password: str) -> None:
    import keyring
    keyring.set_password(KEYRING_SERVICE, "email", email)
    keyring.set_password(KEYRING_SERVICE, email, password)


def load_credentials() -> tuple[str, str] | None:
    try:
        import keyring
        email = keyring.get_password(KEYRING_SERVICE, "email")
        if not email:
            return None
        pw = keyring.get_password(KEYRING_SERVICE, email)
        return (email, pw) if pw else None
    except Exception:
        return None


def forget_credentials() -> None:
    try:
        import keyring
        email = keyring.get_password(KEYRING_SERVICE, "email")
        if email:
            keyring.delete_password(KEYRING_SERVICE, email)
        keyring.delete_password(KEYRING_SERVICE, "email")
    except Exception:
        pass


@dataclass
class AuthResult:
    status: str                 # OK | BIOMETRICS | BAD_CREDENTIALS | ERROR
    message: str = ""
    persona_url: str = ""


@dataclass
class PollResult:
    done: bool
    data: dict = field(default_factory=dict)
    retry_after: float = 0.0
    progress: float | None = None


def _retry_after(resp: requests.Response, default: float = 5.0) -> float:
    try:
        return max(0.5, float(resp.headers.get("Retry-After", default)))
    except (TypeError, ValueError):
        return default


def parse_records(payload: dict) -> list[dict]:
    """Recordset/correlation payloads come as schema.properties + records arrays."""
    if not payload:
        return []
    props = [p.get("name") for p in (payload.get("schema") or {}).get("properties", [])]
    out = []
    for rec in payload.get("records") or []:
        if isinstance(rec, dict):
            out.append(rec)
        elif props:
            out.append(dict(zip(props, rec)))
    return out


def parse_options(js: dict) -> dict:
    """Turn OPTIONS /simulations into {setting: [values]} and {setting: {region: [values]}}.

    The response nests choices by instrumentType and sometimes region. We walk it
    defensively and key by region whenever a region code appears in the path.
    """
    out: dict[str, Any] = {}
    try:
        children = js["actions"]["POST"]["settings"]["children"]
    except (KeyError, TypeError):
        return out
    regions: set[str] = set()

    def walk(node, path, sink):
        if isinstance(node, list):
            vals = [c.get("value") for c in node if isinstance(c, dict) and "value" in c]
            if vals:
                sink.append((tuple(path), vals))
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + [k], sink)

    raw: dict[str, list] = {}
    for name, spec in children.items():
        sink: list = []
        if isinstance(spec, dict) and "choices" in spec:
            walk(spec["choices"], [], sink)
        raw[name] = sink
    for v in raw.get("region", []):
        regions.update(map(str, v[1]))
    for name, sink in raw.items():
        by_region: dict[str, list] = {}
        flat: list = []
        for path, vals in sink:
            reg = next((p for p in path if p in regions), None)
            if reg:
                by_region.setdefault(reg, [])
                by_region[reg] += [x for x in vals if x not in by_region[reg]]
            flat += [x for x in vals if x not in flat]
        if flat:
            out[name] = {"all": flat, "by_region": by_region}
    return out


class BrainClient:
    """Thin, retrying wrapper around requests.Session."""

    is_mock = False

    def __init__(self, api_url: str = API_URL, on_ratelimit: Callable[[dict], None] | None = None):
        self.api = api_url.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"Accept": "application/json"})
        self.persona_url: str = ""
        self.ratelimit: dict = {}
        self.on_ratelimit = on_ratelimit
        self._creds: tuple[str, str] | None = None
        self.last_note: str = ""
        self.session_file = DATA_DIR / ".brain_session.json"
        self._restore_session()

    # -- session persistence: a restart keeps the BRAIN sign-in (token lasts up to ~4 h) ----------
    def _save_session(self) -> None:
        import json as _json
        blob = _json.dumps([{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path,
                             "expires": c.expires} for c in self.s.cookies])
        try:
            self.session_file.parent.mkdir(parents=True, exist_ok=True)
            self.session_file.write_text(blob)
        except OSError:
            pass

    def _restore_session(self) -> None:
        import json as _json
        try:
            items = _json.loads(self.session_file.read_text())
        except (OSError, ValueError):
            return
        now = time.time()
        for c in items:
            if c.get("expires") and c["expires"] < now:
                continue
            self.s.cookies.set(c["name"], c["value"], domain=c.get("domain") or None, path=c.get("path") or "/")

    def _clear_session(self) -> None:
        try:
            self.session_file.unlink()
        except OSError:
            pass

    # -- low level --------------------------------------------------------
    def _url(self, path: str) -> str:
        return path if path.startswith("http") else self.api + path

    def _note_ratelimit(self, resp: requests.Response) -> None:
        h = {k.lower(): v for k, v in resp.headers.items()}
        if "x-ratelimit-remaining" in h:
            try:
                self.ratelimit = {
                    "limit": int(float(h.get("x-ratelimit-limit", 0))),
                    "remaining": int(float(h["x-ratelimit-remaining"])),
                    "reset_s": int(float(h.get("x-ratelimit-reset", 0))),
                    "seen_at": time.time(),
                }
                if self.on_ratelimit:
                    self.on_ratelimit(self.ratelimit)
            except ValueError:
                pass

    def request(self, method: str, path: str, *, retries: int = 4, relogin: bool = True, **kw) -> requests.Response:
        kw.setdefault("timeout", 60)
        last_exc: Exception | None = None
        for attempt in range(retries):
            try:
                r = self.s.request(method, self._url(path), **kw)
            except (requests.ConnectionError, requests.Timeout) as e:
                last_exc = e
                time.sleep(min(30, 2 ** attempt * 2))
                continue
            self._note_ratelimit(r)
            if r.status_code == 401 and relogin and not path.startswith("/authentication"):
                res = self.login()
                if res.status == "BIOMETRICS":
                    raise NeedsBiometrics(res.persona_url)
                if res.status != "OK":
                    raise NotSignedIn(res.message)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                body = r.text[:300]
                # simulation-limit 429s should not be retried blindly
                if r.status_code == 429 and "LIMIT" in body.upper() and method == "POST":
                    return r
                time.sleep(_retry_after(r, default=min(60, 5 * (attempt + 1))))
                continue
            return r
        if last_exc:
            raise BrainError(f"Network error: {last_exc}")
        return r  # type: ignore[possibly-undefined]

    def _json(self, r: requests.Response) -> Any:
        if not r.content:
            return {}
        try:
            return r.json()
        except ValueError:
            return {"_text": r.text[:500]}

    # -- authentication ---------------------------------------------------
    def login(self, email: str | None = None, password: str | None = None, remember: bool = False) -> AuthResult:
        if email and password:
            self._creds = (email, password)
            if remember:
                save_credentials(email, password)
        if not self._creds:
            self._creds = load_credentials()
        if not self._creds:
            return AuthResult("ERROR", "No saved credentials. Enter email and password on the Connect page.")
        try:
            r = self.s.post(self._url("/authentication"), auth=self._creds, timeout=60)
        except requests.RequestException as e:
            return AuthResult("ERROR", f"Network error: {e}")
        if r.status_code in (200, 201):
            self.persona_url = ""
            self._save_session()
            return AuthResult("OK", "Signed in.")
        if r.status_code == 401 and r.headers.get("WWW-Authenticate", "").lower() == "persona":
            self.persona_url = urljoin(r.url, r.headers.get("Location", ""))
            return AuthResult("BIOMETRICS", "Biometric check required.", self.persona_url)
        if r.status_code == 401:
            return AuthResult("BAD_CREDENTIALS",
                              "Email or password rejected. Stop retrying: repeated failures can lock the account.")
        return AuthResult("ERROR", f"HTTP {r.status_code}: {r.text[:300]}")

    def complete_biometrics(self) -> AuthResult:
        if not self.persona_url:
            return AuthResult("ERROR", "No biometric check is pending.")
        r = self.s.post(self.persona_url, timeout=60)
        if r.status_code in (200, 201):
            self.persona_url = ""
            self._save_session()
            return AuthResult("OK", "Biometric sign-in complete.")
        if r.status_code == 401 and r.headers.get("WWW-Authenticate", "").lower() == "persona":
            return AuthResult("BIOMETRICS", "BRAIN says the face check isn't finished yet. Finish it in the browser tab, then click again.",
                              self.persona_url)
        return AuthResult("ERROR", f"HTTP {r.status_code}: {r.text[:300]}")

    def auth_info(self) -> dict | None:
        r = self.s.get(self._url("/authentication"), timeout=30)
        if r.status_code == 200:
            return self._json(r)
        return None

    def logout(self) -> None:
        try:
            self.s.delete(self._url("/authentication"), timeout=30)
        finally:
            self.s.cookies.clear()
            self._clear_session()

    # -- metadata ---------------------------------------------------------
    def sim_options(self) -> dict:
        r = self.request("OPTIONS", "/simulations")
        return parse_options(self._json(r)) if r.ok else {}

    def operators(self) -> list[dict]:
        r = self.request("GET", "/operators")
        js = self._json(r) if r.ok else []
        return js if isinstance(js, list) else js.get("results", [])

    def data_fields(self, region: str, universe: str, delay: int, dataset_id: str = "", search: str = "",
                    instrument_type: str = "EQUITY", max_pages: int = 60) -> list[dict]:
        params: dict[str, Any] = dict(instrumentType=instrument_type, region=region, delay=delay,
                                      universe=universe, limit=50, offset=0)
        if dataset_id:
            params["dataset.id"] = dataset_id
        if search:
            params["search"] = search
        out: list[dict] = []
        self.last_note = ""
        # BRAIN caps search queries at offset + limit <= 100.
        pages = 2 if search else max_pages
        total = 0
        for page in range(pages):
            params["offset"] = page * 50
            r = self.request("GET", "/data-fields", params=params)
            if not r.ok:
                if out:          # keep what we already have
                    self.last_note = f"Stopped after {len(out)} fields: {r.text[:150]}"
                    break
                raise BrainError(f"data-fields HTTP {r.status_code}: {r.text[:200]}", r.status_code)
            js = self._json(r)
            res = js.get("results", [])
            total = int(js.get("count", 0))
            out += [normalize_field(x) for x in res]
            if len(out) >= total or not res:
                break
        if search and total > len(out):
            self.last_note = (f"Search matched {total} fields but BRAIN returns at most 100 for a search. "
                              "Use Dataset ID (no search) to load all of them.")
        return out

    def datasets(self, region: str, universe: str, delay: int, instrument_type: str = "EQUITY",
                 theme: bool = False) -> list[dict]:
        params = dict(instrumentType=instrument_type, region=region, delay=delay, universe=universe, limit=50)
        if theme:
            params["theme"] = "true"  # only datasets in an active theme (as on the BRAIN Data page)
        out: list[dict] = []
        for page in range(40):
            params["offset"] = page * 50
            r = self.request("GET", "/data-sets", params=params)
            if not r.ok:
                break
            js = self._json(r)
            res = js.get("results", [])
            out += res
            if len(out) >= int(js.get("count", 0)) or not res:
                break
        return out

    def user_self(self) -> dict:
        r = self.request("GET", "/users/self")
        return self._json(r) if r.ok else {}

    def user_alphas(self, max_n: int = 3000, page: int = 100) -> list[dict]:
        """The account's own alphas, newest first (GET /users/self/alphas). Not in the official doc."""
        out: list[dict] = []
        offset = 0
        self.last_note = ""
        while len(out) < max_n:
            r = self.request("GET", "/users/self/alphas",
                             params={"limit": page, "offset": offset, "order": "-dateCreated", "hidden": "false"})
            if not r.ok:
                self.last_note = f"Stopped after {len(out)} alphas: HTTP {r.status_code} {r.text[:150]}"
                break
            js = self._json(r) or {}
            res = js.get("results", []) if isinstance(js, dict) else []
            out += res
            offset += page
            if not res or len(out) >= int(js.get("count", 0) or 0):
                break
        return out[:max_n]

    def library_alphas(self, stage: str = "OS", alpha_type: str = "", max_n: int = 6000,
                       on_progress: Callable[[int, int], None] | None = None) -> list[dict]:
        """Every submitted alpha (stage=OS) of one type, newest submission first. Not in the official doc.
        BRAIN stops paging deep lists (~1,000), so when a page fails or runs dry the walk restarts below the
        oldest dateSubmitted seen so far. type is filtered again locally in case the server ignores it."""
        out: dict[str, dict] = {}
        self.last_note = ""
        date_key = "dateSubmitted" if stage == "OS" else "dateCreated"
        before = ""
        total = 0
        for _round in range(40):
            offset, got_new = 0, False
            while len(out) < max_n:
                params: dict[str, Any] = {"stage": stage, "limit": 100, "offset": offset, "order": f"-{date_key}",
                                          "hidden": "false"}
                if alpha_type:
                    params["type"] = alpha_type
                if before:
                    params[f"{date_key}<"] = before
                r = self.request("GET", "/users/self/alphas", params=params)
                if not r.ok:
                    if offset == 0 and not out and not before:
                        raise BrainError(f"alphas HTTP {r.status_code}: {r.text[:200]}", r.status_code)
                    break                     # deep-offset cap: restart below the oldest date
                js = self._json(r) or {}
                res = js.get("results", []) if isinstance(js, dict) else []
                if not before:
                    total = int(js.get("count", 0) or 0)
                for a in res:
                    if not isinstance(a, dict) or not a.get("id"):
                        continue
                    if alpha_type and str(a.get("type", alpha_type)).upper() != alpha_type.upper():
                        continue
                    if a["id"] not in out:
                        out[a["id"]] = a
                        got_new = True
                if on_progress:
                    on_progress(len(out), total)
                offset += 100
                if not res or offset >= int(js.get("count", 0) or 0):
                    break
            dates = [str(a.get(date_key) or "") for a in out.values() if a.get(date_key)]
            oldest = min(dates) if dates else ""
            if not got_new or not oldest or oldest == before or len(out) >= max_n or len(out) >= total > 0:
                break
            before = oldest
        if total and len(out) < total:
            self.last_note = f"Read {len(out)} of {total} {alpha_type or 'alphas'}."
        return list(out.values())[:max_n]

    def diversity(self, user_id: str = "self", grouping: str = "region,delay,dataCategory") -> dict:
        r = self.request("GET", f"/users/{user_id}/activities/diversity", params={"grouping": grouping})
        return self._json(r) if r.ok else {"_error": f"HTTP {r.status_code}: {r.text[:200]}"}

    # -- account feed (endpoints used by open-source BRAIN clients; not in the official doc) ----------
    def _get_json(self, path: str, **params) -> Any:
        r = self.request("GET", path, params=params or None, retries=2)
        return self._json(r) if r.ok else {"_error": f"HTTP {r.status_code}: {r.text[:200]}"}

    def messages(self, limit: int = 40) -> Any:
        """Announcements and notices shown in the BRAIN inbox (GET /users/self/messages)."""
        return self._get_json("/users/self/messages", limit=limit, offset=0)

    def competitions(self) -> Any:
        return self._get_json("/users/self/competitions")

    def pyramid_multipliers(self) -> Any:
        return self._get_json("/users/self/activities/pyramid-multipliers")

    # -- simulations ------------------------------------------------------
    def start_simulation(self, payloads: list[dict]) -> tuple[str | None, int, Any]:
        """POST one payload (dict) or a multi-simulation (list of 2..10). Returns (location, status, body)."""
        body: Any = payloads[0] if len(payloads) == 1 else payloads
        r = self.request("POST", "/simulations", json=body)
        loc = r.headers.get("Location")
        return (self._url(loc) if loc else None), r.status_code, self._json(r)

    def poll(self, url: str) -> PollResult:
        r = self.request("GET", url)
        js = self._json(r)
        if r.status_code >= 400:
            return PollResult(True, {"status": "ERROR", "message": f"HTTP {r.status_code}: {r.text[:300]}"})
        if r.headers.get("Retry-After") and float(r.headers.get("Retry-After") or 0) > 0:
            return PollResult(False, js, _retry_after(r), js.get("progress") if isinstance(js, dict) else None)
        return PollResult(True, js if isinstance(js, dict) else {})

    def get_simulation(self, sim_id_or_url: str) -> dict:
        path = sim_id_or_url if sim_id_or_url.startswith("http") else f"/simulations/{sim_id_or_url}"
        return self._json(self.request("GET", path))

    def get_alpha(self, alpha_id: str) -> dict:
        r = self.request("GET", f"/alphas/{alpha_id}")
        if not r.ok:
            raise BrainError(f"alpha {alpha_id} HTTP {r.status_code}", r.status_code)
        return self._json(r)

    def _long_poll(self, method: str, path: str, max_wait: float, empty_is_pending: bool = True) -> dict:
        deadline = time.time() + max_wait
        first = True
        while time.time() < deadline:
            r = self.request(method if first else "GET", path)
            first = False
            if r.status_code == 404:
                return {"_error": "not found"}
            if r.status_code >= 400:
                return {"_error": f"HTTP {r.status_code}: {r.text[:300]}"}
            if r.headers.get("Retry-After") or (empty_is_pending and len(r.content or b"") < 5):
                time.sleep(_retry_after(r))
                continue
            return self._json(r)
        return {"_error": f"timed out after {int(max_wait)} s"}

    def recordset(self, alpha_id: str, name: str, max_wait: float = 120) -> dict:
        return self._long_poll("GET", f"/alphas/{alpha_id}/recordsets/{name}", max_wait)

    def check(self, alpha_id: str, max_wait: float = 900) -> dict:
        return self._long_poll("GET", f"/alphas/{alpha_id}/check", max_wait)

    def correlations(self, alpha_id: str, kind: str = "prod", max_wait: float = 600) -> dict:
        return self._long_poll("GET", f"/alphas/{alpha_id}/correlations/{kind}", max_wait)

    def submit(self, alpha_id: str, max_wait: float = 900) -> dict:
        r = self.request("POST", f"/alphas/{alpha_id}/submit")
        if r.status_code >= 400 and r.status_code != 409:
            return {"_error": f"HTTP {r.status_code}: {r.text[:300]}"}
        return self._long_poll("GET", f"/alphas/{alpha_id}/submit", max_wait)

    def super_selection(self, selection: str, region: str, delay: int = 1, selection_limit: int = 100,
                        selection_handling: str = "POSITIVE", instrument_type: str = "EQUITY") -> dict:
        """How many of your alphas a SuperAlpha selection picks. Costs no simulation.
        Same call as ace_lib.run_selection: GET /simulations/super-selection."""
        params = {"settings.instrumentType": instrument_type, "settings.region": region, "settings.delay": int(delay),
                  "selection": selection, "limit": 10, "selectionLimit": int(selection_limit),
                  "selectionHandling": selection_handling}
        r = self.request("GET", "/simulations/super-selection", params=params, retries=2)
        js = self._json(r)
        if not r.ok:
            msg = js if not isinstance(js, dict) else (js.get("message") or js.get("detail") or js.get("selection") or js)
            return {"_error": f"HTTP {r.status_code}: {str(msg)[:300]}"}
        if not isinstance(js, dict):
            return {"_error": f"unexpected reply: {str(js)[:200]}"}
        sample = js.get("results") or []
        return {"count": js.get("count"), "message": js.get("message", ""),
                "sample": [a.get("id") if isinstance(a, dict) else a for a in sample][:10]}

    def set_properties(self, alpha_id: str, name: str = "", tags: list[str] | None = None,
                       description: str = "", kind: str = "REGULAR") -> bool:
        payload: dict[str, Any] = {}
        if name:
            payload["name"] = name
        if tags:
            payload["tags"] = tags
        if description:
            if (kind or "").upper() == "SUPER":
                payload["combo"] = {"description": description}
                payload["selection"] = {"description": description}
            else:
                payload["regular"] = {"description": description}
        if not payload:
            return True
        return self.request("PATCH", f"/alphas/{alpha_id}", json=payload, retries=1, timeout=20).ok


def normalize_field(x: dict) -> dict:
    ds = x.get("dataset") or {}
    return dict(
        id=x.get("id"),
        dataset_id=ds.get("id", "") if isinstance(ds, dict) else str(ds),
        type=(x.get("type") or "").upper(),
        coverage=x.get("coverage"),
        alpha_count=x.get("alphaCount"),
        user_count=x.get("userCount"),
        description=x.get("description", ""),
    )


# ---------------------------------------------------------------------------
# Offline mock: same interface, fake numbers, used for Demo mode and tests.
# ---------------------------------------------------------------------------
class _Resp:
    def __init__(self, status=200, js=None, headers=None):
        self.status_code, self._js, self.headers = status, js, headers or {}
        self.content = b"x" if js is not None else b""
        self.ok = status < 400
        self.text = str(js)

    def json(self):
        return self._js


class MockBrain(BrainClient):
    """Pretends to be BRAIN. Numbers are random but deterministic per expression."""

    is_mock = True

    def __init__(self, sim_seconds: float = 2.0, on_ratelimit=None, daily_limit: int = 5000):
        super().__init__("mock://brain", on_ratelimit)
        self.sim_seconds = sim_seconds
        self._sims: dict[str, dict] = {}
        self._alphas: dict[str, dict] = {}
        self._n = 0
        self._remaining = daily_limit
        self._limit = daily_limit
        self.signed_in = False

    def login(self, email=None, password=None, remember=False):
        self.signed_in = True
        return AuthResult("OK", "Demo mode: signed in to the fake BRAIN.")

    def complete_biometrics(self):
        return AuthResult("OK", "Demo mode.")

    def auth_info(self):
        return {"user": {"id": "DEMO"}, "token": {"expiry": 14400},
                "permissions": ["MULTI_SIMULATION", "CONSULTANT"]} if self.signed_in else None

    def sim_options(self):
        return {}

    def operators(self):
        return []

    def data_fields(self, region, universe, delay, dataset_id="", search="", instrument_type="EQUITY",
                    max_pages=60):
        base = dataset_id or "demo1"
        out = []
        for i, (suffix, typ) in enumerate([("est_eps_fy1", "MATRIX"), ("est_eps_fy2", "MATRIX"),
                                            ("revision_score", "MATRIX"), ("n_up", "MATRIX"),
                                            ("n_down", "MATRIX"), ("news_sentiment", "VECTOR")]):
            out.append(dict(id=f"{base}_{suffix}", dataset_id=base, type=typ, coverage=0.6 + 0.05 * i,
                            alpha_count=50 * i, user_count=10 * i, description=f"Demo field {suffix}"))
        return out

    def datasets(self, *a, **k):
        return [{"id": "demo1", "name": "Demo dataset", "coverage": 0.8, "fieldCount": 6}]

    def user_self(self):
        return {"id": "DEMO"}

    def user_alphas(self, max_n=3000, page=100):
        return [{"id": "MOCK1", "status": "ACTIVE", "settings": {"region": "USA", "universe": "TOP3000", "delay": 1,
                 "neutralization": "SUBINDUSTRY"}, "regular": {"code": "rank(ts_delta(close, 5))"},
                 "is": {"sharpe": 1.7, "fitness": 1.1, "turnover": 0.3}, "dateCreated": "2026-12-01"},
                {"id": "MOCK2", "status": "UNSUBMITTED", "settings": {"region": "GLB"},
                 "regular": {"code": "a = ts_rank(x, 20);\ngroup_neutralize(-a, industry)"}, "is": {}}][:max_n]

    def library_alphas(self, stage="OS", alpha_type="", max_n=6000, on_progress=None):
        rng = random.Random(7)
        out = []
        n = {"SUPER": 4, "REGULAR": 12}.get((alpha_type or "").upper(), 16)
        for i in range(n):
            sup = (alpha_type or "").upper() == "SUPER" or (not alpha_type and i % 4 == 0)
            sh = round(rng.uniform(1.6, 3.2), 2)
            a = {"id": f"LIB{'S' if sup else 'R'}{i:03d}", "type": "SUPER" if sup else "REGULAR", "status": "ACTIVE",
                 "dateSubmitted": f"2022-{1 + i % 12:02d}-15T10:00:00-05:00", "dateCreated": "2026-01-01T00:00:00-05:00",
                 "name": f"lib{i}", "tags": ["AlphaFactory"] if i % 3 == 0 else [],
                 "settings": {"region": ["GLB", "USA", "ASI"][i % 3], "universe": "TOP3000", "delay": 1, "decay": 4,
                              "neutralization": "INDUSTRY", "truncation": 0.08, "maxTrade": "ON"},
                 "is": {"sharpe": sh, "fitness": round(sh * 0.6, 2), "turnover": round(rng.uniform(0.05, 0.4), 3),
                        "returns": round(rng.uniform(0.05, 0.2), 3), "drawdown": 0.05, "margin": 0.0008},
                 "classifications": [{"id": "DATA_USAGE:SINGLE_DATA_SET", "name": "Single Data Set Alpha"}]}
            if sup:
                a["selection"] = {"code": "turnover < 0.2 && prod_correlation < 0.6"}
                a["combo"] = {"code": "combo_a(alpha, nlength = 250, mode = 'algo2')"}
            else:
                a["regular"] = {"code": f"group_rank(ts_rank(ts_backfill(anl4_eps_fy{i % 3}, 60), 252), industry)"}
            seed = int(hashlib.md5(a["id"].encode()).hexdigest()[:8], 16)
            cum, pnl = 0.0, []
            r2 = random.Random(seed)
            for d in range(2520):
                cum += r2.gauss(sh / math.sqrt(252) * 1e5, 1e5)
                pnl.append([_date(d), round(cum, 2)])
            self._alphas[a["id"]] = dict(a, _pnl=pnl)
            out.append(a)
            if on_progress:
                on_progress(len(out), n)
        return out[:max_n]

    def messages(self, limit=40):
        return {"count": 1, "results": [{"id": "m1", "title": "Power Pool theme for January",
                "description": "<p>The Power Pool theme for January is <b>Analyst Estimates</b>.</p>",
                "dateCreated": "2026-12-15T10:00:00Z"}]}

    def competitions(self):
        return {"results": [{"id": "SPC", "name": "Systematic Prediction Challenge", "status": "ACCEPTED"}]}

    def pyramid_multipliers(self):
        return {"pyramids": [{"category": {"id": "analyst", "name": "Analyst"}, "region": "USA", "delay": 1,
                              "multiplier": 1.4}]}

    def diversity(self, user_id="self", grouping=""):
        return {"count": 3, "results": [{"region": "USA", "delay": 1, "dataCategory": "analyst", "alphaCount": 2},
                                        {"region": "GLB", "delay": 1, "dataCategory": "model", "alphaCount": 1}]}

    def _rl(self, n):
        self._remaining = max(0, self._remaining - n)
        self.ratelimit = {"limit": self._limit, "remaining": self._remaining, "reset_s": 3600,
                          "seen_at": time.time()}
        if self.on_ratelimit:
            self.on_ratelimit(self.ratelimit)

    def start_simulation(self, payloads):
        if self._remaining < len(payloads):
            return None, 429, {"message": "SIMULATION_LIMIT_EXCEEDED"}
        self._n += 1
        sid = f"S{self._n}"
        kids = []
        for p in payloads:
            self._n += 1
            kid = f"S{self._n}"
            self._sims[kid] = dict(payload=p, t0=time.time(), parent=sid)
            kids.append(kid)
        self._sims[sid] = dict(children=kids if len(payloads) > 1 else None, t0=time.time(),
                               payload=payloads[0] if len(payloads) == 1 else None)
        self._rl(len(payloads))
        return f"mock://brain/simulations/{sid}", 201, {}

    def super_selection(self, selection, region, delay=1, selection_limit=100, selection_handling="POSITIVE",
                        instrument_type="EQUITY"):
        if not selection or selection.count("(") != selection.count(")"):
            return {"_error": "HTTP 400: invalid selection expression"}
        n = 5 + int(hashlib.md5(selection.encode()).hexdigest()[:4], 16) % 200
        return {"count": min(n, int(selection_limit)), "message": "", "sample": [f"MOCKSEL{i}" for i in range(3)]}

    def _finish(self, sid):
        sim = self._sims[sid]
        p = sim["payload"]
        if p.get("type") == "SUPER":
            if not p.get("combo") or not p.get("selection"):
                return {"id": sid, "status": "ERROR", "message": "combo and selection are required", "location":
                        {"property": "combo" if not p.get("combo") else "selection", "line": 1, "start": 0, "end": 0}}
            expr = f"SUPER|{p['selection']}|{p['combo']}"
        else:
            expr = p["regular"]
        if "BAD_FIELD" in expr or expr.count("(") != expr.count(")"):
            return {"id": sid, "status": "ERROR", "message": "Attempted to use unknown variable \"BAD_FIELD\"",
                    "regular": expr}
        if "alpha" not in sim:
            seed = int(hashlib.md5(expr.encode()).hexdigest()[:8], 16)
            rng = random.Random(seed)
            sharpe = round(rng.uniform(-1.5, 2.8), 2)
            to = round(rng.uniform(0.02, 0.6), 4)
            ret = round(abs(sharpe) * rng.uniform(0.02, 0.05) * (1 if sharpe > 0 else -1), 4)
            fit = round(sharpe * math.sqrt(abs(ret) / max(to, 0.125)), 2)
            aid = f"MOCK{seed % 10**6:06d}"
            checks = [
                {"name": "LOW_SHARPE", "result": "PASS" if sharpe >= 1.58 else "FAIL", "limit": 1.58, "value": sharpe},
                {"name": "LOW_FITNESS", "result": "PASS" if fit >= 1 else "FAIL", "limit": 1.0, "value": fit},
                {"name": "LOW_TURNOVER", "result": "PASS" if to >= 0.01 else "FAIL", "limit": 0.01, "value": to},
                {"name": "HIGH_TURNOVER", "result": "PASS" if to <= 0.7 else "FAIL", "limit": 0.7, "value": to},
                {"name": "CONCENTRATED_WEIGHT", "result": "PASS"},
                {"name": "LOW_SUB_UNIVERSE_SHARPE", "result": rng.choice(["PASS", "PASS", "FAIL"])},
                {"name": "SELF_CORRELATION", "result": "PENDING"},
            ]
            days = 2520
            drift = sharpe / math.sqrt(252) * 1e5
            pnl, cum, d0 = [], 0.0, 0
            for i in range(days):
                cum += rng.gauss(drift, 1e5)
                pnl.append([f"2016-01-{1 + i % 28:02d}" if False else _date(i), round(cum, 2)])
            self._alphas[aid] = {
                "id": aid, "type": p.get("type", "REGULAR"), "settings": p["settings"], "regular": {"code": expr},
                "is": {"sharpe": sharpe, "fitness": fit, "turnover": to, "returns": ret,
                       "drawdown": round(rng.uniform(0.02, 0.2), 4), "margin": round(ret / (2 * to * 252) if to else 0, 6),
                       "longCount": rng.randint(300, 1500), "shortCount": rng.randint(300, 1500), "checks": checks},
                "_pnl": pnl,
            }
            sim["alpha"] = aid
        out = {"id": sid, "status": "COMPLETE", "alpha": sim["alpha"]}
        if p.get("type") == "SUPER":
            out.update(combo=p["combo"], selection=p["selection"])
        else:
            out["regular"] = expr
        return out

    def poll(self, url):
        sid = url.rsplit("/", 1)[-1]
        sim = self._sims.get(sid)
        if not sim:
            return PollResult(True, {"status": "ERROR", "message": "unknown simulation"})
        el = time.time() - sim["t0"]
        if el < self.sim_seconds:
            return PollResult(False, {"progress": round(el / self.sim_seconds, 2)}, 0.5, el / self.sim_seconds)
        if sim.get("children"):
            return PollResult(True, {"id": sid, "status": "COMPLETE", "children": sim["children"]})
        return PollResult(True, self._finish(sid))

    def get_simulation(self, sim_id_or_url):
        sid = sim_id_or_url.rsplit("/", 1)[-1]
        return self._finish(sid)

    def get_alpha(self, alpha_id):
        a = self._alphas.get(alpha_id)
        if not a:
            raise BrainError("not found", 404)
        return {k: v for k, v in a.items() if not k.startswith("_")}

    def recordset(self, alpha_id, name, max_wait=120):
        a = self._alphas.get(alpha_id)
        if not a:
            return {"_error": "not found"}
        if name == "pnl":
            return {"schema": {"properties": [{"name": "date"}, {"name": "pnl"}]}, "records": a["_pnl"]}
        if name == "yearly-stats":
            return {"schema": {"properties": [{"name": "year"}, {"name": "sharpe"}]},
                    "records": [[str(2016 + i), round(a["is"]["sharpe"] + random.uniform(-1, 1), 2)] for i in range(10)]}
        return {"_error": "demo mode has only pnl and yearly-stats"}

    def check(self, alpha_id, max_wait=900):
        a = self.get_alpha(alpha_id)
        checks = [dict(c) for c in a["is"]["checks"]]
        for c in checks:
            if c["name"] == "SELF_CORRELATION":
                c.update(result="PASS", value=0.31, limit=0.7)
        checks.append({"name": "PROD_CORRELATION", "result": "PASS", "value": 0.52, "limit": 0.7})
        return {"is": {"checks": checks}}

    def correlations(self, alpha_id, kind="prod", max_wait=600):
        return {"schema": {"properties": [{"name": "min"}, {"name": "max"}, {"name": "alphas"}]},
                "records": [[0.5, 0.6, 3], [0.6, 0.7, 1]], "max": 0.64, "min": -0.2}

    def submit(self, alpha_id, max_wait=900):
        return {"_error": "Demo mode never submits anything."}

    def set_properties(self, *a, **k):
        return True

    def request(self, method, path, **kw):
        class _R:
            ok, status_code, text = True, 200, "{}"
        return _R()


def _date(i: int) -> str:
    import datetime as _dt
    d = _dt.date(2014, 1, 2) + _dt.timedelta(days=int(i * 365.25 / 252))
    return d.isoformat()
