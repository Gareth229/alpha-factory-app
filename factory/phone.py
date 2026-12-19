"""Phone access: open the laptop's app from a phone on the same Wi-Fi (or over Tailscale), behind a PIN.

Streamlit listens on localhost by default. Turning phone access on switches [server] address to 0.0.0.0 in
.streamlit/config.toml and restarts the app. Every visitor that isn't this computer must enter the PIN first.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
from pathlib import Path

from . import store
from .config import APP_DIR

KV_KEY = "phone"
CFG = APP_DIR / ".streamlit" / "config.toml"
PORT = 8501
MAX_TRIES = 5


def _hash(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()


def settings(path=None) -> dict:
    return store.kv_get(KV_KEY, {}, path=path) or {}


def set_pin(pin: str, path=None) -> None:
    if not (pin.isdigit() and 6 <= len(pin) <= 12):
        raise ValueError("Use 6 to 12 digits.")
    salt = secrets.token_hex(16)
    s = settings(path)
    s.update(salt=salt, hash=_hash(pin, salt))
    store.kv_set(KV_KEY, s, path=path)


def check_pin(pin: str, path=None) -> bool:
    s = settings(path)
    if not s.get("hash") or not pin:
        return False
    return hmac.compare_digest(_hash(pin, s["salt"]), s["hash"])


def has_pin(path=None) -> bool:
    return bool(settings(path).get("hash"))


def listening_address(cfg: Path = CFG) -> str:
    from .sync import _server_address
    try:
        return _server_address(cfg.read_text()) or "0.0.0.0"
    except OSError:
        return "localhost"


def set_enabled(on: bool, path=None, cfg: Path = CFG) -> None:
    """Write the listening address (takes effect after a restart) and remember the choice."""
    from .sync import set_server_address
    text = cfg.read_text() if cfg.exists() else ""
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(set_server_address(text, "0.0.0.0" if on else "localhost"))
    s = settings(path)
    s["on"] = bool(on)
    store.kv_set(KV_KEY, s, path=path)


def is_local(ip: str | None) -> bool:
    """True for this computer. Streamlit reports a loopback visitor as None (st.context.ip_address)."""
    if ip is None:
        return True
    if not ip:
        return False
    try:
        return ipaddress.ip_address(ip.split("%")[0]).is_loopback
    except ValueError:
        return False


def addresses() -> list[dict]:
    """This computer's addresses a phone could use: Wi-Fi/LAN and Tailscale (100.64.0.0/10)."""
    found: dict[str, str] = {}
    try:  # the address of the default route (no packet is sent)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 80))
        found[s.getsockname()[0]] = "Wi-Fi / network"
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.setdefault(info[4][0], "network")
    except OSError:
        pass
    out = []
    ts_net = ipaddress.ip_network("100.64.0.0/10")
    for ip, kind in found.items():
        a = ipaddress.ip_address(ip)
        if a.is_loopback or a.is_link_local:
            continue
        out.append({"ip": ip, "kind": "Tailscale" if a in ts_net else kind, "url": f"http://{ip}:{PORT}"})
    return sorted(out, key=lambda x: x["kind"] != "Wi-Fi / network")


def restart() -> None:
    """Exit with code 3: start.bat relaunches the app (same as after an update)."""
    os._exit(3)


# ---------------------------------------------------------------------------------------------------------------
# Secure phone app over Tailscale (HTTPS). `tailscale serve` proxies https://<laptop>.<tailnet>.ts.net to
# localhost:8501, so the app itself stays on localhost and only the owner's own Tailscale devices can reach it.
# HTTPS is what lets a phone install the page as a real home-screen app (standalone window, own icon).
# ---------------------------------------------------------------------------------------------------------------
import json as _json
import shutil as _shutil
import subprocess as _sp

_TS_WIN = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"


def tailscale_cli() -> str | None:
    found = _shutil.which("tailscale")
    if found:
        return found
    return str(_TS_WIN) if _TS_WIN.exists() else None


def _ts(*args: str, timeout: int = 30) -> _sp.CompletedProcess:
    cli = tailscale_cli()
    if not cli:
        raise RuntimeError("Tailscale isn't installed on this laptop.")
    return _sp.run([cli, *args], capture_output=True, text=True, timeout=timeout,
                   creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))


def tailscale_url() -> str | None:
    """https://<laptop>.<tailnet>.ts.net, or None when Tailscale isn't running/signed in."""
    try:
        r = _ts("status", "--json")
        dns = (_json.loads(r.stdout or "{}").get("Self") or {}).get("DNSName", "").rstrip(".")
        return f"https://{dns}" if dns else None
    except Exception:  # noqa: BLE001
        return None


def serve_status() -> bool:
    try:
        r = _ts("serve", "status", "--json")
        return f":{PORT}" in (r.stdout or "") or f"127.0.0.1:{PORT}" in (r.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def serve_on() -> str:
    """Start the HTTPS link in the background. Returns Tailscale's message (it prints a link if HTTPS
    certificates still need switching on in the Tailscale admin page)."""
    r = _ts("serve", "--bg", str(PORT), timeout=60)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if r.returncode != 0:
        raise RuntimeError(out[:500] or "tailscale serve failed")
    return out


def serve_off() -> str:
    r = _ts("serve", "--https=443", "off")
    return ((r.stdout or "") + (r.stderr or "")).strip()


PROXY_HEADERS = ("tailscale-user-login", "tailscale-user-name", "x-forwarded-for", "x-forwarded-host",
                 "x-real-ip", "forwarded")


def is_local_visitor(ip: str | None, headers: dict | None) -> bool:
    """This computer, and not a phone coming in through a local proxy such as `tailscale serve`."""
    if headers:
        low = {str(k).lower() for k in headers.keys()}
        if any(h in low for h in PROXY_HEADERS):
            return False
    return is_local(ip)


def _cli(argv: list[str]) -> int:
    """Server setup:  python -m factory.phone --set-pin 123456   (turns on the phone link too)."""
    import getpass
    if argv[:1] == ["--set-pin"]:
        pin = argv[1] if len(argv) > 1 else getpass.getpass("New PIN (6 to 12 digits): ")
        set_pin(pin)
        s = settings()
        s["serve"] = True
        store.kv_set(KV_KEY, s)
        print("PIN saved.")
        return 0
    print("usage: python -m factory.phone --set-pin [PIN]")
    return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(_cli(sys.argv[1:]))
