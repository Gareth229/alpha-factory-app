"""Alpha Factory: local UI for simulating BRAIN alphas without copy-paste.

Run with:  streamlit run app.py   (start.bat does this for you)
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import os
import re
import statistics
import random
import time
from html import escape as html_escape

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from factory import (__version__, ai, analysis, desktop, feed, guide, library, market, phone, powerpool, robust,
                     keystore, share, spc, store, sweep, tagging, theme, updater)
from factory import backup, maintenance, nearpass, telemetry, tipjar
from factory.brain import BrainClient, MockBrain, forget_credentials, load_credentials, parse_records
from factory.config import (DATA_DIR, BASE_SETTINGS, DAILY_SUBMIT_LIMIT, DAILY_SUPER_SUBMIT_LIMIT, FALLBACK_OPTIONS, GOLD_DENY,
                            KNOWN_OPERATORS, LOOKBACKS, PLATFORM_URL, REGION_PRESETS, SIGN_FLIP_REGIONS,
                            SUPER_DEFAULTS, SUPER_SELECTION_HANDLING)
from factory.export import code_text, to_claude, to_csv
from factory.gates import all_fails, local_gates, overall, platform_fails
from factory.help import HELP
from factory.importer import parse as parse_import
from factory.precheck import analyze, analyze_super, sign_flip
from factory.superalpha import (COMBO_TEMPLATES, SELECTION_TEMPLATES, SUPER_IDEAS, compact_defs, op_reference)
from factory.templates import ROLES, TEMPLATES, Ctx, FieldSpec, generate
from factory.sync import (GitHubRepo, SyncService, alpha_brief, apply_update, default_repo, fields_tsv, load_token,
                          remote_version, save_token)
from factory.worker import Worker, load_pnl

st.set_page_config(page_title=theme.APP_NAME, page_icon=":material/bubble_chart:", layout="wide",
                   initial_sidebar_state="auto")
store.init_db()
keystore.ensure_backend()
if tipjar.is_supporter(store.kv_get("tipjar", None) or {}):  # cosmetic thank-you themes
    theme.THEMES.update(tipjar.SUPPORTER_THEMES)
theme.inject(store.kv_get("theme", theme.DEFAULT_THEME), store.kv_get("theme_accent", "") or None)
if store.kv_get("bg_market", True):
    market.ensure_background()
    st.markdown(theme.market_layer(data=market.cached()), unsafe_allow_html=True)


def pwa_head() -> None:
    """Add the web-app manifest and icons to the page head, so a phone can install the app on its home screen."""
    js = """<script>
    const d = window.parent.document;
    if (!d.querySelector('link[rel="manifest"]')) {
      const add = (tag, attrs) => { const e = d.createElement(tag);
        for (const k in attrs) e.setAttribute(k, attrs[k]); d.head.appendChild(e); };
      add('link', {rel: 'manifest', href: '/app/static/manifest.json'});
      add('link', {rel: 'apple-touch-icon', href: '/app/static/apple-touch-icon.png'});
      add('link', {rel: 'icon', type: 'image/png', sizes: '192x192', href: '/app/static/icon-192.png'});
      add('meta', {name: 'theme-color', content: '#081426'});
      add('meta', {name: 'mobile-web-app-capable', content: 'yes'});
      add('meta', {name: 'apple-mobile-web-app-capable', content: 'yes'});
      add('meta', {name: 'apple-mobile-web-app-status-bar-style', content: 'black-translucent'});
      add('meta', {name: 'apple-mobile-web-app-title', content: 'Alpha Factory'});
    }
    </script>"""
    if hasattr(st, "iframe"):      # Streamlit >= 1.5x; components.html is being removed
        st.iframe(js, height=1)
    else:
        components.html(js, height=0)


# ---------------------------------------------------------------------------
# runtime singletons (survive reruns and browser refreshes)
# ---------------------------------------------------------------------------
@st.cache_resource
def runtime() -> dict:
    def on_rl(rl):
        store.kv_set("ratelimit", rl)

    # Real BRAIN only. ALPHA_FACTORY_DEMO=1 (developer screenshots/tests) swaps in the offline mock.
    mode = "demo" if os.environ.get("ALPHA_FACTORY_DEMO") == "1" else "real"
    client = MockBrain(on_ratelimit=on_rl) if mode == "demo" else BrainClient(on_ratelimit=on_rl)
    if mode == "demo":
        client.login()
    worker = Worker(client)
    saved = store.kv_get("runner_cfg", {})
    for k, v in saved.items():
        if hasattr(worker.cfg, k):
            setattr(worker.cfg, k, v)
    rt = {"mode": mode, "client": client, "worker": worker, "on_rl": on_rl}
    rt["sync"] = SyncService(lambda: rt["client"], lambda: rt["worker"], single_instance=True)
    rt["sync"].start()
    if mode == "real":
        updater.AUTO.start(lambda: update_source(), __version__, lambda: rt["worker"].alive())
        threading.Thread(target=desktop.ensure_once, name="desktop-icon", daemon=True).start()
        if updater.take_resume_flag():
            # v3.7.4: an update restarted the app while the runner was running: start it again by itself.
            def _resume():
                time.sleep(5)
                store.log("App restarted after an update: starting the runner again (running sims resume first).")
                rt["worker"].start()
            threading.Thread(target=_resume, name="resume-runner", daemon=True).start()
    return rt


RT = runtime()
updater.mark_seen()     # v4.1: updates wait while someone is using the app
telemetry.ping_once_today(__version__)


def set_mode(mode: str) -> None:
    if RT["worker"].alive():
        st.error("Stop the runner before switching mode.")
        return
    RT["mode"] = mode
    RT["client"] = MockBrain(on_ratelimit=RT["on_rl"]) if mode == "demo" else BrainClient(on_ratelimit=RT["on_rl"])
    if mode == "demo":
        RT["client"].login()
    RT["worker"].client = RT["client"]
    store.kv_set("mode", mode)
    store.kv_set("ratelimit", {})
    st.session_state.pop("auth", None)


def client():
    return RT["client"]


def worker() -> Worker:
    return RT["worker"]


def sync() -> SyncService:
    return RT["sync"]


def gh_repo() -> GitHubRepo | None:
    t = load_token()
    return GitHubRepo(*t) if t else None


def is_demo() -> bool:
    return RT["mode"] == "demo"


def is_owner() -> bool:
    """The developer's own copy holds the private mailbox token; shared copies don't."""
    return gh_repo() is not None


def maint_now() -> tuple[bool, str]:
    """(active, message) for a shared copy during an update window. The owner's copy is never blocked."""
    if is_owner() or is_demo():
        return False, ""
    try:
        cfg = (updater.update_config() or {}).get("maintenance")
        active, _until, msg = maintenance.window(cfg)
        return active, msg
    except Exception:  # noqa: BLE001
        return False, ""


def auth_info(force: bool = False) -> dict | None:
    a = st.session_state.get("auth")
    if force or a is None or time.time() - a["t"] > 120:
        try:
            info = client().auth_info()
        except Exception:  # noqa: BLE001
            info = None
        st.session_state["auth"] = a = {"t": time.time(), "info": info}
    return a["info"]


def has_multi() -> bool:
    info = auth_info() or {}
    perms = info.get("permissions") or []
    return (not perms) or ("MULTI_SIMULATION" in perms)


# ---------------------------------------------------------------------------
# shared widgets
# ---------------------------------------------------------------------------
def options_for(name: str, region: str | None = None) -> list:
    opts = store.kv_get("sim_options", {}) or {}
    o = opts.get(name) or {}
    if region and o.get("by_region", {}).get(region):
        return o["by_region"][region]
    return o.get("all") or FALLBACK_OPTIONS.get(name, [])


def settings_form(prefix: str, default_region: str = "USA") -> dict:
    regions = options_for("region") or list(REGION_PRESETS)
    regions = [r for r in regions if r in REGION_PRESETS] + [r for r in regions if r not in REGION_PRESETS]
    c = st.columns([1.1, 1.3, 0.7, 0.8, 0.9, 1.4, 0.9])
    region = c[0].selectbox("Region", regions, index=regions.index(default_region) if default_region in regions else 0,
                            key=f"{prefix}_region")
    p = REGION_PRESETS.get(region, REGION_PRESETS["USA"])
    unis = options_for("universe", region)
    uni_default = p["universe"] if p["universe"] in unis else unis[0]
    universe = c[1].selectbox("Universe", unis, index=unis.index(uni_default), key=f"{prefix}_uni_{region}")
    delays = [int(d) for d in options_for("delay", region)] or [1, 0]
    delay = c[2].selectbox("Delay", delays, index=delays.index(1) if 1 in delays else 0, key=f"{prefix}_delay_{region}")
    decay = c[3].number_input("Decay", 0, 512, int(p["decay"]), key=f"{prefix}_decay_{region}")
    trunc = c[4].number_input("Truncation", 0.0, 1.0, float(p["truncation"]), 0.01, format="%.3f",
                              key=f"{prefix}_trunc_{region}")
    neuts = options_for("neutralization", region)
    nd = p["neutralization"] if p["neutralization"] in neuts else neuts[0]
    neut = c[5].selectbox("Neutralization", neuts, index=neuts.index(nd), key=f"{prefix}_neut_{region}")
    mt = c[6].selectbox("Max Trade", ["ON", "OFF"], index=0 if p["maxTrade"] == "ON" else 1,
                        key=f"{prefix}_mt_{region}")
    with st.expander("More settings"):
        e = st.columns(4)
        nan = e[0].selectbox("NaN handling", ["OFF", "ON"], key=f"{prefix}_nan")
        past = e[1].selectbox("Pasteurization", ["ON", "OFF"], key=f"{prefix}_past")
        test = e[2].text_input("Test period", BASE_SETTINGS["testPeriod"], key=f"{prefix}_test",
                               help="P0Y = whole IS. P2Y holds out the last 2 years as a test window.")
        mode = e[3].selectbox("Simulation mode", ["FULL", "QUICK"], key=f"{prefix}_mode")
    st.caption(f"ℹ️ {region}: {p['note']}" + (" Sign-flip twins are on by default here." if region in SIGN_FLIP_REGIONS else ""))
    s = dict(BASE_SETTINGS)
    s.update(region=region, universe=universe, delay=int(delay), decay=int(decay), truncation=round(float(trunc), 4),
             neutralization=neut, maxTrade=mt, nanHandling=nan, pasteurization=past, testPeriod=test,
             simulationMode=mode)
    return s


def allowed_ops() -> set[str] | None:
    ops = store.kv_get("operators", None)
    return set(ops) if ops else None


def precheck(expr: str, region: str, op_cap: int | None, field_cap: int | None):
    return analyze(expr, field_index=store.field_index(region), allowed_ops=allowed_ops(), op_cap=op_cap,
                   field_cap=field_cap)


def enqueue(items: list[dict], batch: str, twins: bool, source: str) -> tuple[int, int, int]:
    with st.spinner(f"Adding {len(items)} alpha(s) to the queue..."):
        created, dupes, tw = _enqueue(items, batch, twins, source)
    queued_notice(created, dupes, tw, batch)
    return created, dupes, tw


def queued_notice(created: int, dupes: int, tw: int, batch: str) -> None:
    """Clear, lasting confirmation after any Queue button: toast now, banner on every page for a minute."""
    if created or tw:
        text = f"✅ Queued {created} alpha(s)" + (f" + {tw} twin(s)" if tw else "") + f" in batch **{batch}**."
        if dupes:
            text += f" {dupes} already simulated before were skipped."
        st.toast(f"Queued {created + tw} in {batch}", icon=":material/check_circle:")
        kind = "success"
    else:
        text = (f"Nothing new was queued: all {dupes} alpha(s) were already simulated before. "
                "Their results are on **Results**.")
        st.toast("Nothing new: already simulated", icon=":material/info:")
        kind = "warning"
    st.session_state["flash"] = {"text": text, "kind": kind, "t": time.time(), "batch": batch}


def flash_banner() -> None:
    f = st.session_state.get("flash")
    if not f or time.time() - f["t"] > 90:
        return
    with st.container(border=True):
        c = st.columns([5, 1.1, 0.9])
        (c[0].success if f["kind"] == "success" else c[0].warning)(f["text"])
        c[1].button("Open Run", key="flash_run", on_click=go, args=("Run",), type="primary", width="stretch",
                    icon=":material/play_circle:")
        if c[2].button("Dismiss", key="flash_x", width="stretch"):
            st.session_state.pop("flash", None)
            st.rerun()


def _enqueue(items: list[dict], batch: str, twins: bool, source: str) -> tuple[int, int, int]:
    created = dupes = tw = 0
    for it in items:
        rid, new = store.add_alpha(it["expression"], it["settings"], tag=it.get("tag", ""), batch=batch,
                                   mechanism=it.get("mechanism", ""), rationale=it.get("rationale", ""),
                                   sign_note=it.get("sign_note", ""), source=source)
        created += new
        dupes += not new
        if twins and it["settings"].get("region") in SIGN_FLIP_REGIONS:
            _, new2 = store.add_alpha(sign_flip(it["expression"]), it["settings"],
                                      tag=(it.get("tag") or f"r{rid}") + "-flip", batch=batch,
                                      mechanism=it.get("mechanism", ""), rationale="Sign-flip twin of " + (it.get("tag") or str(rid)),
                                      sign_note=it.get("sign_note", ""), source=source, twin_of=rid)
            tw += new2
    store.log(f"Queued {created} new + {tw} twins into batch '{batch}' ({dupes} duplicates skipped).")
    return created, dupes, tw


def sims_left_text() -> str:
    rl = store.kv_get("ratelimit", {}) or {}
    if not rl.get("remaining") and rl.get("remaining") != 0:
        return "unknown until the first sim"
    age = time.time() - rl.get("seen_at", time.time())
    reset_in = max(0, rl.get("reset_s", 0) - age)
    return f"{rl['remaining']} / {rl.get('limit', '?')} (reset in {int(reset_in // 3600)}h{int(reset_in % 3600 // 60):02d})"


def sims_short() -> str:
    rl = store.kv_get("ratelimit", {}) or {}
    if rl.get("remaining") is None:
        return "sims left: after first run"
    return f"{rl['remaining']:,} sims left"


def status_items() -> list[tuple[str, str]]:
    info = auth_info()
    w = worker()
    items = []
    items.append(("live", "BRAIN connected") if info else ("bad", "Not signed in"))
    if w.alive():
        items.append(("live", "Runner live"))
    elif w.state.paused_reason:
        items.append(("warn", f"Paused · {w.state.paused_reason}"))
    else:
        items.append(("", "Runner idle"))
    c = store.counts()
    items.append(("", f"{c.get('QUEUED', 0)} queued · {c.get('RUNNING', 0)} running"))
    items.append(("", sims_short()))
    return items


def status_capsule() -> None:
    st.markdown(f'<div class="af-status-float">{theme.chips(status_items())}</div>', unsafe_allow_html=True)


def rows_df(rows: list[dict]) -> pd.DataFrame:
    recs = []
    for r in rows:
        m, s = r.get("metrics") or {}, r.get("settings") or {}
        fails = all_fails(r)
        recs.append({
            "row": r["id"], "tag": r.get("tag") or "", "kind": "SUPER" if r.get("kind") == "SUPER" else "",
            "batch": r.get("batch") or "", "status": r["status"],
            "verdict": overall(r), "sharpe": m.get("sharpe"), "fitness": m.get("fitness"),
            "turnover %": None if m.get("turnover") is None else round(m["turnover"] * 100, 1),
            "returns %": None if m.get("returns") is None else round(m["returns"] * 100, 2),
            "drawdown %": None if m.get("drawdown") is None else round(m["drawdown"] * 100, 2),
            "margin bps": None if m.get("margin") is None else round(m["margin"] * 1e4, 1),
            "2Y~": r.get("two_year_sharpe"), "fails": ", ".join(fails),
            "mechanism": r.get("mechanism") or "", "flag": r.get("sign_note") or "",
            "region": s.get("region"), "universe": s.get("universe"), "decay": s.get("decay"),
            "neut": s.get("neutralization"), "alpha_id": r.get("alpha_id") or "",
            "candidate": "★" if r.get("candidate") else "", "expression": code_text(r),
            "labels": (r.get("labels") or "").replace(",", ", "), "notes": r.get("notes") or "",
            "error": r.get("error") or "",
        })
    return pd.DataFrame(recs)


def style_verdict(df: pd.DataFrame):
    def color(v):
        if v == "PASS":
            return "color:#4FBF8F;font-weight:600"
        if v == "PASS*":
            return "color:#7FA9DE;font-weight:600"
        if v == "FAIL":
            return "color:#E57373;font-weight:600"
        return ""
    return df.style.map(color, subset=["verdict"]).format(precision=2, na_rep="")


def quick_brief(mode: str, notes: str, extra: dict | None = None, region: str = "Claude picks",
                universe: str = "Claude picks", dataset: str = "Claude picks") -> None:
    if load_token() is None:  # no Claude link (e.g. a colleague's copy): ask the in-app AI instead
        st.session_state["ai_pending"] = (
            f"{notes} Region: {region}. Universe: {universe}. Dataset: {dataset}. Give 10 mechanically different "
            "alphas with a one-line economic rationale each, then the same alphas as JSON Lines for the Import page.")
        go("Ask AI")
        st.rerun()
    try:
        msg = sync().send_brief(region, universe, dataset, mode, notes, extra)
        st.toast(msg, icon=":material/send:")
        store.log(f"Brief sent to Claude ({mode}).")
    except Exception as e:  # noqa: BLE001
        st.error(f"Couldn't send to Claude: {e}")


def board() -> None:
    """Research board: where the work stands, by batch, so nothing gets lost between sessions."""
    theme.section("Research board")
    with store.connect() as con:
        recs = [dict(r) for r in con.execute(
            """SELECT batch, COALESCE(kind,'REGULAR') AS kind, status, COUNT(*) AS n, MAX(updated_at) AS t
               FROM alphas WHERE batch IS NOT NULL AND batch!='' GROUP BY batch, kind, status""")]
    if not recs:
        st.markdown('<div class="af-empty">Batches show up here with their progress and best result.</div>',
                    unsafe_allow_html=True)
        return
    by: dict[str, dict] = {}
    for r in recs:
        b = by.setdefault(r["batch"], {"batch": r["batch"], "kind": r["kind"], "queued": 0, "running": 0, "done": 0,
                                       "errors": 0, "t": 0})
        key = {"QUEUED": "queued", "RUNNING": "running", "DONE": "done"}.get(r["status"], "errors")
        b[key] += r["n"]
        b["t"] = max(b["t"], r["t"] or 0)
        if r["kind"] == "SUPER":
            b["kind"] = "SUPER"
    top = sorted(by.values(), key=lambda x: -x["t"])[:8]
    for b in top:
        done = store.list_alphas(["DONE"], batch=b["batch"], limit=500)
        b["pass"] = sum(1 for r in done if overall(r).startswith("PASS"))
        shs = [(r.get("metrics") or {}).get("sharpe") for r in done]
        shs = [x for x in shs if x is not None]
        b["best sharpe"] = max(shs) if shs else None
        total = b["queued"] + b["running"] + b["done"] + b["errors"]
        b["progress"] = (b["done"] + b["errors"]) / total if total else 0
        b["stage"] = ("simulating" if b["running"] or b["queued"] else
                      "has a pass: review" if b["pass"] else "finished")
        b["updated"] = dt.datetime.fromtimestamp(b["t"]).strftime("%d %b %H:%M") if b["t"] else ""
    df = pd.DataFrame(top)[["batch", "kind", "stage", "progress", "done", "pass", "best sharpe", "errors", "updated"]]
    df["kind"] = df["kind"].map(lambda k: "SUPER" if k == "SUPER" else "")
    with st.container(border=True, key="board"):
        st.dataframe(df, hide_index=True, width="stretch",
                     column_config={"progress": st.column_config.ProgressColumn("progress", min_value=0, max_value=1),
                                    "best sharpe": st.column_config.NumberColumn(format="%.2f")})


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------
def go(page: str) -> None:
    st.session_state["page"] = page


# ---------------------------------------------------------------------------
# Chai kwa Dreams (v4.0): optional tips, never a lock
# ---------------------------------------------------------------------------
def tip_state() -> dict:
    s = tipjar.state(store.kv_get)
    if store.kv_get("tipjar", None) is None:
        store.kv_set("tipjar", s)
    return s


def _tip_save(s: dict) -> None:
    store.kv_set("tipjar", s)


def _tip_amounts(key: str) -> tuple[int, int]:
    """v4.1: small KES taps (5-50), the dollar sizes, and any amount. A pop-up button pre-picks its amount."""
    opts = tipjar.QUICK_KES + [tipjar.kes(u) for u in tipjar.AMOUNTS_USD]
    usd_of = {tipjar.kes(u): u for u in tipjar.AMOUNTS_USD}
    pre = st.session_state.pop("tip_pick", None)
    if pre is not None:
        st.session_state[key] = pre if pre in opts else None
    default = tipjar.kes(tipjar.DEFAULT_USD)
    st.session_state.setdefault(key, default)
    pick = st.pills("Chai size", opts, key=key,
                    format_func=lambda k: f"${usd_of[k]} · KES {k:,}" if k in usd_of else f"KES {k}")
    if pre is not None:
        st.session_state[f"{key}_anyin"] = int(pre)
    elif pick and st.session_state.get(f"{key}_lastpick") != pick:
        st.session_state[f"{key}_anyin"] = int(pick)          # tapping a size fills the box
    st.session_state[f"{key}_lastpick"] = pick
    st.session_state.setdefault(f"{key}_anyin", int(pick or default))
    kes_amt = int(st.number_input("Or any amount (KES). Hata tano bob ni chai ☕", min_value=1, step=5,
                                  key=f"{key}_anyin"))
    return usd_of.get(kes_amt, 0), kes_amt


def _tip_how(kes_amt: int) -> None:
    c = tipjar.TIP_CONFIG
    if c.get("pay_link"):
        st.link_button(f"Pay KES {kes_amt:,} with M-Pesa (prompt on your phone)", c["pay_link"], type="primary",
                       icon=":material/phone_iphone:")
        st.caption("Opens a secure payment page. Type your Safaricom number and approve the M-Pesa prompt on your phone.")
    lines = []
    if c.get("mpesa_till"):
        lines.append(f"**M-Pesa → Lipa na M-Pesa → Buy Goods** · Till **{c['mpesa_till']}** · Amount **KES {kes_amt:,}**")
    if c.get("mpesa_paybill"):
        lines.append("**M-Pesa → Lipa na M-Pesa → Pay Bill**, then enter (tap a box to copy):")
    if c.get("mpesa_phone"):
        lines.append(f"**M-Pesa → Send Money** · **{c['mpesa_phone']}** ({c.get('mpesa_name') or 'Dreams'}) · "
                     f"Amount **KES {kes_amt:,}**")
    if lines:
        st.markdown("\n\n".join(lines))
        if c.get("mpesa_paybill"):
            k1, k2, k3 = st.columns(3)
            k1.caption("Business number")
            k1.code(c["mpesa_paybill"], language=None)
            k2.caption("Account number")
            k2.code(c.get("mpesa_account") or "Dreams", language=None)
            k3.caption("Amount (KES)")
            k3.code(str(kes_amt), language=None)
        st.caption(f"Dollar amounts are approximate (KES {tipjar.KES_PER_USD} per $). Any amount is welcome.")
    else:
        st.info("The developer is setting up M-Pesa details. Check back soon. Asante for the thought! 🙏")
    if c.get("card_url"):
        st.link_button("Tip by card (outside Kenya)", c["card_url"], icon=":material/credit_card:")


def _tip_done_button(key: str) -> None:
    code = st.text_input("M-Pesa code (optional, stays on your computer)", key=f"{key}_code", placeholder="e.g. TLK3XXXXXX")
    if st.button("Nimeshatuma · I've tipped", key=f"{key}_done", type="primary", icon=":material/favorite:"):
        s = tip_state()
        tipjar.mark_tipped(s)
        if code.strip():
            s["last_code"] = code.strip()[:20]
        _tip_save(s)
        theme.THEMES.update(tipjar.SUPPORTER_THEMES)
        st.balloons()
        st.success(random.choice(tipjar.THANKS) + " Two supporter themes are now on **Appearance**.")


@st.dialog("Toa chai 😂☕")
def tip_dialog(reason: str = "") -> None:
    if reason:
        st.markdown(f"**{reason}**")
    st.markdown(f"### {tipjar.saying()}")
    st.caption("Totally optional. Every feature stays free and unlocked, tip or no tip.")
    _, kes_amt = _tip_amounts("tipd_amt")
    _tip_how(kes_amt)
    _tip_done_button("tipd")
    if st.button("Not now", key="tipd_later"):
        _tip_save(tipjar.mark_not_now(tip_state()))
        st.rerun()


def maybe_tip_nudge(reason: str) -> None:
    """Call only at good moments (something useful just happened). Shows at most once per session."""
    if st.session_state.get("tip_nudged"):
        return
    s = tip_state()
    if tipjar.should_remind(s, good_moment=True):
        st.session_state["tip_nudged"] = True
        _tip_save(tipjar.mark_prompted(s))
        tip_dialog(reason)


def tip_button(kes_amt: int, key: str, label: str | None = None) -> None:
    """Gold gradient pill (CSS .st-key-tipbtn_*) that opens Toa chai with this amount picked."""
    def _go():
        st.session_state["tip_pick"] = int(kes_amt)
        go("Tip")
    with st.container(key=f"tipbtn_{key}"):
        st.button(label or f"Toa KES {kes_amt} ☕", key=f"tipb_{key}", on_click=_go, width="stretch")


@st.dialog("Toa chai 😂☕")
def tip_moment_dialog(text: str, kes_amt: int) -> None:
    st.markdown(f"### {text}")
    st.caption("Any amount is welcome, hata tano bob. Nothing is ever locked, tip or no tip.")
    tip_button(kes_amt, "dlg")
    c1, c2 = st.columns(2)
    with c1:
        tip_button(50 if kes_amt < 50 else 100, "dlg2", f"Or KES {50 if kes_amt < 50 else 100} 🔥")
    if c2.button("Next time", key="tipm_later", width="stretch"):
        st.rerun()


def _tip_numbers() -> tuple[int, float | None, int]:
    with store.connect() as con:
        done = con.execute("SELECT COUNT(*) FROM alphas WHERE status='DONE'").fetchone()[0]
        try:
            best = con.execute("SELECT MAX(CAST(json_extract(metrics,'$.sharpe') AS REAL)) FROM alphas "
                               "WHERE status='DONE' AND kind!='SUPER'").fetchone()[0]
        except Exception:  # noqa: BLE001  (old SQLite without JSON1)
            best = None
    passers = st.session_state.get("tip_ready_n") or 0
    return int(done), (round(float(best), 2) if best is not None else None), int(passers)


def tip_watch(page: str) -> None:
    """v4.1: notice what just happened and show a tip moment, without being a nuisance:
    - Friday: one pop-up a week, at a different time each week;
    - a new best Sharpe or alphas ready to submit: a pop-up at most once a week;
    - anything else (finished sims, new passers): a slim strip with a quick button, at most every few hours,
      shown once and gone on the next click;
    - nothing for the first days of use or for a week after a tip."""
    try:
        s = tip_state()
        if tipjar.friday_due(s, seed=str(s.get("first_use", ""))):
            _tip_save(tipjar.mark_friday(s))
            tip_moment_dialog(*tipjar.moment("friday"))
            return
        kind, n, sh = tipjar.detect_moment(s, *_tip_numbers())
        _tip_save(s)
        if not kind or tipjar.quiet(s):
            return
        text, amt = tipjar.moment(kind, n=n, sh=sh)
        if tipjar.popup_ok(s, kind=kind):
            _tip_save(tipjar.mark_prompted(s))
            tip_moment_dialog(text, amt)
            return
        if not tipjar.strip_ok(s):
            return
        s["last_strip"] = time.time()
        _tip_save(s)
        with st.container(key="tipstrip"):
            c1, c2 = st.columns([6, 1.6], vertical_alignment="center")
            c1.markdown(f"☕ {text}")
            with c2:
                tip_button(amt, "strip")
    except Exception:  # noqa: BLE001  (a tip prompt must never break a page)
        pass


def idea_card() -> None:
    title, why, how = tipjar.idea_of_the_day()
    s = tip_state()
    with st.container(border=True):
        st.markdown(f"💡 **Check this out: {title}.** {why}")
        st.caption(f"How you might express it: `{how}`")
        if not tipjar.is_supporter(s):
            c1, c2 = st.columns([5, 1.3], vertical_alignment="center")
            c1.caption(tipjar.SAYINGS[tipjar.today_index(len(tipjar.SAYINGS))])
            c2.button("Chai ☕", key="idea_tip", on_click=go, args=("Tip",), width="stretch")


def page_tip():
    st.markdown('<div class="af-note-bg" aria-hidden="true"></div>', unsafe_allow_html=True)
    theme.page_title("Toa chai 😂☕", "Alpha Factory is free, forever. If it saved you time, a small tip keeps it going.")
    st.markdown("<div style='font-size:1.05rem'>💛 <b>Any amount is welcome</b>, hata KES 5. Pick a size or type your own.</div>",
                unsafe_allow_html=True)
    s = tip_state()
    if tipjar.is_supporter(s):
        st.success("⭐ **Supporter.** Asante sana! Your two supporter themes are on **Appearance**.")
    st.markdown(f"#### {tipjar.saying()}")
    st.markdown("Dreams builds this app and keeps improving it. Tips pay for the server, the AI and "
                "the coffee behind every update. **Nothing is ever locked:** every feature works the same with or "
                "without a tip.")
    theme.section("1 · Pick a size")
    _, kes_amt = _tip_amounts("tipp_amt")
    theme.section("2 · Send it")
    _tip_how(kes_amt)
    theme.section("3 · Tell the app (honour system)")
    st.caption("This only switches on your Supporter badge and themes. Nothing is checked or sent anywhere, "
               "and the occasional friendly reminder still says hi now and then.")
    _tip_done_button("tipp")
    theme.section("Our promises")
    proms = list(tipjar.PROMISES)
    if telemetry.enabled():
        proms.append(("Counted, not watched", "Once a day the app tells the developer 'one copy is in use today'. "
                                              "Nothing else. Switch it off on Setup."))
    cols = st.columns(len(proms))
    for col, (t, d) in zip(cols, proms):
        with col.container(border=True):
            st.markdown(f"🛡️ **{t}**")
            st.caption(d)
    with st.expander("Look at some ideas"):
        for t, why, how in random.sample(tipjar.IDEAS, 5):
            st.markdown(f"**{t}.** {why}  \n<span class='af-muted'>`{how}`</span>", unsafe_allow_html=True)


def page_start():
    setup_banner()
    update_banner()
    c = store.counts()
    done = store.list_alphas(["DONE"], limit=500)
    n_pass = sum(1 for r in done if overall(r).startswith("PASS"))
    mode = "live on BRAIN"
    st.markdown(
        f'<div class="af-hero">{theme.wave_svg()}'
        f'<div class="af-eyebrow"><span class="af-dot live"></span>'
        f'Local research engine · v{__version__} · {mode}</div>'
        f'<h1>Hypotheses in.<br>Tested alphas out.</h1>'
        f'<p>Pick a dataset, give each field an economic role, and the engine simulates every idea on BRAIN.<br>'
        f'No copy-paste, no duplicate sims, nothing submitted without you.</p></div>',
        unsafe_allow_html=True)
    _, b1, b2, b3, _ = st.columns([0.9, 1.1, 1, 0.9, 0.9])
    if b1.button("Ask Claude for ideas", type="primary", width="stretch", icon=":material/auto_awesome:",
                 help="One click: Claude picks a promising, less crowded region and dataset, writes a batch, "
                      "and the app simulates it. Results come back here."):
        quick_brief("Claude picks", "One-click idea request from Home. Pick a less crowded dataset with a clear "
                                    "economic story and send a batch.")
    b2.button("Build a SuperAlpha", width="stretch", icon=":material/join_inner:", on_click=go, args=("SuperAlpha",))
    b3.button("Start a batch", width="stretch", icon=":material/science:", on_click=go, args=("Factory",))
    if not is_demo() and not auth_info():
        st.button("Sign in to BRAIN first", icon=":material/key:", on_click=go, args=("Connect",), type="tertiary")

    idea_card()
    ts_ = tip_state()
    ms = tipjar.new_milestone(ts_, int(c.get("DONE", 0)))
    if ms:
        _tip_save(ts_)
        st.balloons()
        st.success(ms)
        maybe_tip_nudge(ms)

    theme.section("Pipeline")
    orbs = [("01 · QUEUE", c.get("QUEUED", 0), "waiting", "Ideas lined up", "Built in Factory or pasted from Claude.", "Factory"),
            ("02 · SIMULATE", c.get("RUNNING", 0), "on BRAIN now", "Running", "Multi-sim batches, crash-safe, rate-limit aware.", "Run"),
            ("03 · TEST", c.get("DONE", 0), "finished", "Tested", "Every gate scored, PnL saved locally.", "Results"),
            ("04 · DECIDE", n_pass, "clear all gates", "Ready to review", "Check correlation, then submit by hand.", "Submit")]
    for col, (step, num, label, title, text, target) in zip(st.columns(4, gap="medium"), orbs):
        with col.container(border=True, key=f"orb_{target.replace(' ', '_')}"):
            st.markdown(f'<div class="af-step">{step}</div><div class="af-orb-num">{num:,}</div>'
                        f'<div class="af-orb-label">{label}</div><div class="af-orb-title">{title}</div>'
                        f'<div class="af-orb-text">{text}</div>', unsafe_allow_html=True)
            st.button(f"Open {target}", key=f"go_{target}", type="tertiary", icon=":material/arrow_outward:",
                      on_click=go, args=(target,))

    board()

    theme.section("Latest signals")
    rows = store.list_alphas(["DONE"], limit=6)
    with st.container(border=True, key="signals"):
        if not rows:
            st.markdown('<div class="af-empty">No simulations yet. Results stream in here as the runner finishes them.</div>',
                        unsafe_allow_html=True)
        else:
            html_rows = ['<div class="af-signal-row head"><span>tag</span><span>verdict</span><span>sharpe</span>'
                         '<span>fitness</span><span>expression</span><span>pnl</span></div>']
            for r in rows:
                m = r.get("metrics") or {}
                pnl = [x["pnl"] for x in load_pnl(r["alpha_id"])] if r.get("alpha_id") else []
                sh = "—" if m.get("sharpe") is None else f"{m['sharpe']:.2f}"
                fi = "—" if m.get("fitness") is None else f"{m['fitness']:.2f}"
                tag = theme.html.escape((r.get("tag") or f"#{r['id']}")[:14])
                expr = theme.html.escape(" ".join(r["expression"].split()))
                html_rows.append(f'<div class="af-signal-row"><span class="num">{tag}</span>'
                                 f'<span>{theme.verdict_pill(overall(r))}</span><span class="num">{sh}</span>'
                                 f'<span class="num">{fi}</span><span class="expr">{expr}</span>'
                                 f'<span>{theme.sparkline(pnl)}</span></div>')
            st.markdown("".join(html_rows), unsafe_allow_html=True)
    st.markdown('<div class="af-footnote">Never submits on its own · identical alphas are never re-simulated · '
                'stops at your daily-limit reserve · pre-checks fields and Gold operators first</div>',
                unsafe_allow_html=True)


def page_connect():
    theme.page_title('Connect', 'Sign in to BRAIN with your own account.')
    if is_demo():
        if not auth_info():
            client().login()
            auth_info(force=True)
        return

    cl = client()
    saved = load_credentials()
    info = auth_info()
    if info:
        user = (info.get("user") or {}).get("id", "?")
        exp = (info.get("token") or {}).get("expiry")
        perms = info.get("permissions") or []
        st.success(f"Signed in as {user}. Session time left: {int(exp // 60) if exp else '?'} min.")
        st.caption("Permissions: " + (", ".join(perms) if perms else "not reported"))
        if perms and "MULTI_SIMULATION" not in perms:
            st.warning("Your account has no MULTI_SIMULATION permission: the runner will send one alpha per request.")
    if cl.persona_url:
        st.warning("BRAIN wants a biometric (face) check.")
        b = st.columns(2)
        b[0].link_button("1️⃣ Open face check", cl.persona_url, width="stretch")
        if b[1].button("2️⃣ I finished the face check", type="primary", width="stretch"):
            res = cl.complete_biometrics()
            (st.success if res.status == "OK" else st.error)(res.message)
            auth_info(force=True)
            if res.status == "OK":
                worker().state.paused_reason = ""
                st.rerun()

    with st.form("login"):
        st.subheader("Sign in")
        email = st.text_input("BRAIN email", value=saved[0] if saved else "")
        pw = st.text_input("Password", type="password",
                           placeholder="saved in Credential Manager" if saved else "")
        remember = st.checkbox("Remember in Windows Credential Manager", value=True)
        go = st.form_submit_button("Sign in", type="primary")
    if go:
        if pw:
            res = cl.login(email, pw, remember=remember)
        else:
            res = cl.login()
        if res.status == "OK":
            st.success(res.message)
        elif res.status == "BIOMETRICS":
            st.rerun()
        else:
            st.error(res.message)
        auth_info(force=True)

    c = st.columns(3)
    if c[0].button("Refresh platform lists (settings + operators)", disabled=not info):
        with st.spinner("Asking BRAIN..."):
            try:
                opts = cl.sim_options()
                if opts:
                    store.kv_set("sim_options", opts)
                ops = cl.operators()
                names = sorted({o.get("name") for o in ops if isinstance(o, dict) and o.get("name")})
                if names:
                    store.kv_set("operators", names)
                    store.kv_set("operator_defs", compact_defs(ops))
                st.success(f"Loaded {len(opts)} setting lists and {len(names)} operators.")
            except Exception as e:  # noqa: BLE001
                st.error(f"Couldn't load lists: {e}")
    if c[1].button("Sign out"):
        cl.logout()
        auth_info(force=True)
        st.rerun()
    if c[2].button("Forget saved password"):
        forget_credentials()
        st.success("Removed from Credential Manager.")
    ops = store.kv_get("operators")
    st.caption(f"Operator list: {'from your account (' + str(len(ops)) + ')' if ops else 'built-in Gold list (sign in and refresh to use yours)'}")
    github_setup()


def github_setup():
    st.divider()
    st.subheader("🤝 Claude link (GitHub)")
    st.caption("One private repo connects this app to Claude: Claude drops batches in, the app sends fields, "
               "results and your improvement requests back, and the Update button pulls new versions.")
    saved = load_token()
    with st.form("gh"):
        repo = st.text_input("Repo (owner/name)", value=(saved[0] if saved else default_repo()))
        tok = st.text_input("GitHub token", type="password",
                            placeholder="saved in Credential Manager" if saved else "github_pat_...")
        go = st.form_submit_button("Save and test", type="primary")
    if go:
        token = tok or (saved[1] if saved else "")
        if not repo or not token:
            st.error("Enter the repo and a token.")
        else:
            ok, msg = GitHubRepo(repo, token).check()
            if ok:
                save_token(repo, token)
                st.success(msg + " Saved in Windows Credential Manager.")
            else:
                st.error(msg)
    with st.expander("How to make the token (2 minutes, once)"):
        st.markdown(
            "1. github.com → your photo → **Settings** → **Developer settings** → **Personal access tokens** → "
            "**Fine-grained tokens** → **Generate new token**.\n"
            "2. Name: `alpha-factory`. Expiration: 1 year.\n"
            "3. Repository access: **Only select repositories** → pick the alpha factory repo.\n"
            "4. Permissions → Repository permissions → **Contents: Read and write**. Nothing else.\n"
            "5. Generate, copy, paste above. GitHub shows it only once.")


def page_factory():
    theme.page_title('Factory', 'Dataset → field roles → hypotheses that have a reason to exist.')
    st.subheader("1 · Settings")
    s = settings_form("fac", st.session_state.get("last_region", "USA"))
    region = s["region"]
    st.session_state["last_region"] = region

    st.subheader("2 · Fields")
    tab_api, tab_paste, tab_cached = st.tabs(["Load from BRAIN", "Paste a field list", "Already loaded"])
    with tab_api:
        c = st.columns([2, 2, 1])
        ds = c[0].text_input("Dataset ID", placeholder="a dataset ID from BRAIN's Data page", key="fac_ds")
        search = c[1].text_input("…or search text", key="fac_search")
        if c[2].button("Load fields", type="primary", width="stretch"):
            with st.spinner("Fetching field list..."):
                try:
                    fl = client().data_fields(region, s["universe"], s["delay"], dataset_id=ds.strip(), search=search.strip())
                    store.upsert_fields(region, s["universe"], s["delay"], fl)
                    st.session_state["fac_fields"] = fl
                    st.success(f"{len(fl)} fields loaded and saved for pre-checks.")
                    repo = gh_repo()
                    if repo is not None:
                        key = f"{region}_{s['universe']}_D{s['delay']}_{ds.strip() or 'search-' + search.strip()}"
                        try:
                            repo.put_file(f"outbox/fields/{key}.tsv", fields_tsv(fl), f"fields {key}")
                            st.caption(f"Also sent to Claude as `{key}`. Ask Claude to assign roles.")
                        except Exception as e:  # noqa: BLE001
                            st.caption(f"(Couldn't send fields to Claude: {e})")
                    if getattr(client(), "last_note", ""):
                        st.warning(client().last_note)
                except Exception as e:  # noqa: BLE001
                    st.error(f"Couldn't load: {e}")
    with tab_paste:
        st.caption("One field per line: `field_id [MATRIX|VECTOR] [coverage 0-1]`. Extra words are ignored.")
        txt = st.text_area("Field list", height=140, key="fac_paste")
        if st.button("Use these fields"):
            fl = []
            for line in txt.splitlines():
                parts = re.split(r"[\s,;|\t]+", line.strip())
                if not parts or not parts[0] or not re.match(r"^[A-Za-z_][\w\.]*$", parts[0]):
                    continue
                typ = next((p.upper() for p in parts[1:] if p.upper() in ("MATRIX", "VECTOR", "GROUP")), "MATRIX")
                cov = next((float(p.strip("%")) / (100 if p.endswith("%") or float(p.strip('%')) > 1 else 1)
                            for p in parts[1:] if re.match(r"^\d+(\.\d+)?%?$", p)), None)
                fl.append(dict(id=parts[0], dataset_id="pasted", type=typ, coverage=cov, alpha_count=None,
                               user_count=None, description=""))
            store.upsert_fields(region, s["universe"], s["delay"], fl)
            st.session_state["fac_fields"] = fl
            st.success(f"{len(fl)} fields ready.")
    with tab_cached:
        cached = store.get_fields(region)
        dsids = sorted({f["dataset_id"] for f in cached})
        pick = st.selectbox("Dataset", ["—"] + dsids, key="fac_cached")
        if pick != "—" and st.button("Use this dataset"):
            st.session_state["fac_fields"] = [f for f in cached if f["dataset_id"] == pick]

    fields = st.session_state.get("fac_fields") or []
    if not fields:
        st.info("Load or paste fields to continue.")
        return

    st.subheader("3 · Roles: what does each field mean?")
    with st.expander("Get roles from Claude (copy fields ➜ paste roles) · what the roles mean", expanded=True):
        for r, d in ROLES.items():
            st.markdown(f"- **{r}**: {d}")
        st.markdown("**Step A.** Copy this block (icon top-right) and send it to Claude:")
        lines = [f"Assign roles for these BRAIN fields ({region} {s['universe']} D{s['delay']}). "
                 "Roles: signal+, signal-, signal?, scale, pair, gate, risk, skip. "
                 "Reply ONLY with lines `field_id: role` and a one-line economic reason after a #.",
                 "field_id | type | coverage | alphas | description"]
        for f in fields:
            cov = f.get("coverage")
            lines.append(f"{f['id']} | {f.get('type') or ''} | {'' if cov is None else f'{cov:.2f}'} | "
                         f"{f.get('alpha_count') if f.get('alpha_count') is not None else ''} | {(f.get('description') or '')[:140]}")
        st.code("\n".join(lines), language=None)
        st.markdown("**Step B.** Paste Claude's `field_id: role` lines here and click *Apply pasted roles*:")
        rtxt = st.text_area("Paste roles", key="fac_roles_paste", height=120)
        if st.button("Apply pasted roles"):
            roles = st.session_state.setdefault("fac_roles", {})
            n = 0
            for line in rtxt.splitlines():
                m = re.match(r"^\s*[-*`]*\s*([A-Za-z_][\w\.]*)`?\s*[:=\-–>]+\s*`?(signal[+\-?]|scale|pair|gate|risk|skip)", line)
                if m:
                    roles[m.group(1)] = m.group(2)
                    n += 1
            st.success(f"{n} roles applied.")
    roles = st.session_state.setdefault("fac_roles", {})
    df = pd.DataFrame([{"field": f["id"], "role": roles.get(f["id"], "skip"), "type": f.get("type"),
                        "coverage": f.get("coverage"), "alphas": f.get("alpha_count"), "users": f.get("user_count"),
                        "description": f.get("description", "")} for f in fields])
    edited = st.data_editor(
        df, hide_index=True, width="stretch", key=f"fac_editor_{len(fields)}_{hash(tuple(roles.items()))}",
        column_config={
            "role": st.column_config.SelectboxColumn("role", options=list(ROLES), required=True, width="small"),
            "coverage": st.column_config.ProgressColumn("coverage", min_value=0, max_value=1, format="%.2f"),
            "description": st.column_config.TextColumn("description", width="large"),
        },
        disabled=["field", "type", "coverage", "alphas", "users", "description"])
    for _, r in edited.iterrows():
        roles[r["field"]] = r["role"]
    low = [f["id"] for f in fields if f.get("coverage") is not None and f["coverage"] < 0.7 and roles.get(f["id"], "skip") != "skip"]
    if low:
        st.caption(f"⚠️ Coverage under 70%: {', '.join(low)}. Templates backfill them; consider a longer backfill.")

    st.subheader("4 · Mechanisms")
    c = st.columns(3)
    chosen = []
    for i, t in enumerate(TEMPLATES):
        with c[i % 3]:
            if st.checkbox(f"**{t.name}** · _{t.mechanism}_", value=t.default_on, key=f"tpl_{t.key}", help=t.blurb):
                chosen.append(t.key)
            st.caption(t.blurb)
    p = st.columns(6)
    lbs = p[0].multiselect("Lookback L", LOOKBACKS, default=[252], key="fac_lb")
    short = p[1].selectbox("Short lookback", LOOKBACKS, index=2, key="fac_short")
    bf = p[2].number_input("Backfill days", 5, 504, 60, key="fac_bf")
    op_cap = p[3].number_input("Operator cap", 1, 64, 8, key="fac_opcap")
    field_cap = p[4].number_input("Field cap", 1, 10, 3, key="fac_fcap")
    group = p[5].text_input("Group", REGION_PRESETS.get(region, REGION_PRESETS["USA"])["group"], key=f"fac_group_{region}")
    pairs_txt = st.text_input("Pairs for spread/residual (optional): `fieldA:fieldB, fieldC:fieldD`. Empty = every signal × every pair field.",
                              key="fac_pairs")
    pairs = [tuple(x.strip() for x in p_.split(":")) for p_ in pairs_txt.split(",") if ":" in p_]

    if st.button("Generate candidates", type="primary"):
        specs = [FieldSpec(f["id"], roles.get(f["id"], "skip"), f.get("type") or "MATRIX", f.get("coverage")) for f in fields]
        ctxs = [Ctx(group=group, lookback=lb, short_lookback=short, backfill=int(bf)) for lb in (lbs or [252])]
        cands = generate(specs, chosen, ctxs, pairs=pairs or None)
        out = []
        for cnd in cands:
            an = precheck(cnd.expression, region, int(op_cap), int(field_cap))
            out.append({"add": an.status != "ERROR", "check": an.status, "ops": an.op_count, "mechanism": cnd.mechanism,
                        "flag": cnd.sign_note, "expression": cnd.expression, "rationale": cnd.rationale,
                        "issues": an.summary() if an.status != "OK" else ""})
        st.session_state["fac_cands"] = out
        st.session_state["fac_cands_settings"] = s

    cands = st.session_state.get("fac_cands")
    if cands is None:
        return
    st.subheader(f"5 · Preview ({len(cands)} candidates)")
    if not cands:
        st.warning("No candidates: give at least one field a signal role (or risk) and tick a mechanism that matches.")
        return
    cdf = pd.DataFrame(cands)
    mech_counts = cdf["mechanism"].value_counts()
    heavy = mech_counts[mech_counts > 3]
    if len(heavy):
        st.caption("ℹ️ More than 3 alphas share a mechanism: " + ", ".join(f"{k} ({v})" for k, v in heavy.items())
                   + ". They'll be correlated; consider fewer fields per mechanism.")
    ed = st.data_editor(cdf, hide_index=True, width="stretch", key=f"fac_cand_editor_{len(cands)}",
                        column_config={"add": st.column_config.CheckboxColumn("add", width="small"),
                                       "expression": st.column_config.TextColumn("expression", width="large"),
                                       "rationale": st.column_config.TextColumn("rationale", width="large")},
                        disabled=["check", "ops", "mechanism", "flag", "rationale", "issues"])
    sel = ed[ed["add"]]
    q = st.columns([2, 1.3, 1.3])
    default_batch = f"{region}-{(st.session_state.get('fac_ds') or 'fields')}-{dt.datetime.now():%m%d-%H%M}"
    batch = q[0].text_input("Batch name", default_batch, key="fac_batch")
    twins = q[1].checkbox("Add sign-flip twins", value=region in SIGN_FLIP_REGIONS, key=f"fac_twins_{region}")
    est = len(sel) * (2 if twins and region in SIGN_FLIP_REGIONS else 1)
    q[2].metric("Sims this costs", est)
    if (sel["check"] == "ERROR").any():
        st.warning("Some ticked rows have pre-check errors (they'd fail on BRAIN). Untick or fix them.")
    if st.button(f"Add {len(sel)} to queue", type="primary", disabled=sel.empty):
        sset = st.session_state["fac_cands_settings"]
        items = [{"expression": r["expression"], "settings": sset, "mechanism": r["mechanism"], "rationale": r["rationale"],
                  "sign_note": r["flag"], "tag": f"F{i + 1}"} for i, (_, r) in enumerate(sel.iterrows())]
        c1, d1, t1 = enqueue(items, batch, twins, "factory")
        st.success(f"Queued {c1} alphas + {t1} twins. {d1} were duplicates of earlier sims and were skipped. Go to **Run**.")


def page_import():
    theme.page_title('Import from Claude', 'Paste a reply. Every code block becomes a queued alpha.')
    txt = st.text_area("Paste Claude's reply, JSON Lines, or plain expressions", height=280, key="imp_text")
    st.markdown("**Default settings** (used when the paste doesn't specify them)")
    s = settings_form("imp", st.session_state.get("last_region", "USA"))
    c = st.columns([2, 1, 1, 1.3])
    batch = c[0].text_input("Batch name", f"claude-{dt.datetime.now():%m%d-%H%M}", key="imp_batch")
    op_cap = c[1].number_input("Operator cap", 1, 64, 8, key="imp_opcap")
    field_cap = c[2].number_input("Field cap", 1, 10, 3, key="imp_fcap")
    twins = c[3].checkbox("Add sign-flip twins (TWN/KOR/CHN)", value=True, key="imp_twins")
    parsed = parse_import(txt)
    if not parsed:
        st.info("Nothing recognised yet.")
        return
    rows = []
    for i, p in enumerate(parsed):
        ss = dict(s)
        ss.update(p.settings)
        an = precheck(p.expression, ss["region"], int(op_cap), int(field_cap))
        rows.append({"add": an.status != "ERROR", "tag": p.tag or f"C{i + 1}", "check": an.status, "ops": an.op_count,
                     "region": ss["region"], "universe": ss["universe"], "decay": ss["decay"], "neut": ss["neutralization"],
                     "mechanism": p.mechanism, "flag": p.sign_note, "expression": p.expression,
                     "rationale": p.rationale, "issues": an.summary() if an.status != "OK" else "",
                     "_settings": ss, "_batch": p.batch})
    df = pd.DataFrame(rows)
    st.subheader(f"{len(rows)} alphas found")
    ed = st.data_editor(df.drop(columns=["_settings", "_batch"]), hide_index=True, width="stretch",
                        key=f"imp_editor_{hash(txt)}",
                        column_config={"add": st.column_config.CheckboxColumn("add", width="small"),
                                       "expression": st.column_config.TextColumn("expression", width="large")},
                        disabled=["check", "ops", "region", "universe", "decay", "neut", "flag", "issues"])
    sel_idx = [i for i, v in enumerate(ed["add"]) if v]
    if st.button(f"Add {len(sel_idx)} to queue", type="primary", disabled=not sel_idx):
        items = []
        for i in sel_idx:
            r, e = rows[i], ed.iloc[i]
            items.append({"expression": e["expression"], "settings": r["_settings"], "tag": e["tag"],
                          "mechanism": e["mechanism"], "rationale": e["rationale"], "sign_note": r["flag"]})
        c1, d1, t1 = enqueue(items, batch, twins, "claude")
        st.success(f"Queued {c1} alphas + {t1} twins ({d1} duplicates skipped). Go to **Run**.")


def page_super():
    theme.page_title('SuperAlpha', 'Combine your submitted alphas: a selection picks them, a combo weights them.')
    st.caption("ℹ️ BRAIN opens SuperAlphas after 100 submitted alphas (Gold included). Below that BRAIN refuses the "
               "sim and no simulation is spent. Preview a selection first: it is free and tells you how many "
               "alphas it picks.")
    tab_build, tab_mine, tab_ref = st.tabs(["Build", "My SuperAlphas", "Operators & tips"])
    with tab_build:
        st.subheader("1 · Settings")
        s = settings_form("sup", st.session_state.get("sup_last_region", "GLB"))
        st.session_state["sup_last_region"] = s["region"]
        c = st.columns([1, 1, 2])
        handlings = options_for("selectionHandling") or SUPER_SELECTION_HANDLING
        sel_h = c[0].selectbox("Selection handling", handlings, key="sup_handling",
                               help="How BRAIN treats the selection value. POSITIVE is the ace_lib default.")
        sel_lim = c[1].number_input("Selection limit", 1, 1000, int(SUPER_DEFAULTS["selectionLimit"]), key="sup_limit",
                                    help="At most this many alphas go in. ace_lib uses 100.")
        c[2].caption("GLB tip: build components on TOP3000 or MINVOL1M and combine them on "
                     "TOPDIV3000. SuperAlpha turnover must be 2% to 40%.")

        mine = library.my_super_templates()
        if mine:
            lab = {f"{r['id']} · {r.get('region')} · Sh {r.get('sharpe')} · TO {r.get('turnover')}": r for r in mine}
            pk = st.selectbox("Start from one of your submitted SuperAlphas", ["(none)"] + list(lab), key="sup_mine")
            if pk != "(none)" and st.session_state.get("sup_mine_last") != pk:
                st.session_state["sup_selection"] = lab[pk]["selection"]
                st.session_state["sup_combo"] = lab[pk]["combo"]
            st.session_state["sup_mine_last"] = pk
        else:
            st.caption("Tip: pull your library (More > My BRAIN) to start from your own submitted SuperAlphas.")

        st.subheader("2 · Selection: which alphas go in")
        names = ["(write my own)"] + [t.name for t in SELECTION_TEMPLATES]
        pick = st.selectbox("Start from", names, key="sup_sel_tpl")
        if pick != "(write my own)" and st.session_state.get("sup_sel_tpl_last") != pick:
            st.session_state["sup_selection"] = next(t.code for t in SELECTION_TEMPLATES if t.name == pick)
        st.session_state["sup_sel_tpl_last"] = pick
        if pick != "(write my own)":
            t = next(t for t in SELECTION_TEMPLATES if t.name == pick)
            st.caption(("✅ " if t.verified else "🔎 ") + t.note)
        selection = st.text_area("Selection code", key="sup_selection", height=90)
        pv = st.columns([1, 3])
        if pv[0].button("Preview selection (free)", disabled=not selection.strip() or not auth_info(),
                        icon=":material/visibility:"):
            with st.spinner("Asking BRAIN which alphas this selects..."):
                res = client().super_selection(selection.strip(), s["region"], s["delay"], int(sel_lim), sel_h)
            st.session_state["sup_preview"] = res
        res = st.session_state.get("sup_preview")
        if res:
            if res.get("_error"):
                pv[1].error(f"BRAIN rejected the selection: {res['_error']}")
            else:
                pv[1].success(f"Selects **{res.get('count')}** alphas. {res.get('message') or ''}")
                if res.get("sample"):
                    pv[1].caption("First few: " + ", ".join(map(str, res["sample"])))

        st.subheader("3 · Combo: how they are weighted")
        cnames = [t.name for t in COMBO_TEMPLATES] + ["(write my own)"]
        cpick = st.selectbox("Start from", cnames, key="sup_combo_tpl")
        if cpick != "(write my own)" and st.session_state.get("sup_combo_tpl_last") != cpick:
            st.session_state["sup_combo"] = next(t.code for t in COMBO_TEMPLATES if t.name == cpick)
        st.session_state["sup_combo_tpl_last"] = cpick
        if cpick != "(write my own)":
            st.caption("✅ " + next(t.note for t in COMBO_TEMPLATES if t.name == cpick))
        combo = st.text_area("Combo code", key="sup_combo", height=90)

        st.subheader("4 · Queue it")
        an = analyze_super(selection, combo, region=s["region"], allowed_ops=allowed_ops())
        if an.errors:
            st.error("; ".join(an.errors))
        for wmsg in an.warnings:
            st.caption("⚠️ " + wmsg)
        q = st.columns([1.3, 1.6, 2.4])
        tag = q[0].text_input("Tag", f"SA-{dt.datetime.now():%m%d-%H%M}", key="sup_tag")
        batch = q[1].text_input("Batch", f"super-{s['region']}-{dt.datetime.now():%m%d}", key="sup_batch")
        idea = q[2].text_input("Idea (one line)", key="sup_idea",
                               placeholder="e.g. low-correlation mix of analyst and model alphas")
        b = st.columns([1, 1, 2])
        if b[0].button("Add to queue (1 sim)", type="primary", disabled=bool(an.errors)):
            ss = dict(s)
            ss.pop("simulationMode", None)
            ss.update(selectionHandling=sel_h, selectionLimit=int(sel_lim))
            _, new = store.add_alpha(combo.strip(), ss, tag=tag, batch=batch, mechanism="superalpha",
                                     rationale=idea, source="super", kind="SUPER", selection=selection.strip())
            queued_notice(int(new), int(not new), 0, batch)
            st.success("Queued. Press Start on **Run** (SuperAlphas run one per request)." if new
                       else "This exact SuperAlpha was already simulated or queued.")
        if b[1].button("Ask Claude to design some", icon=":material/auto_awesome:",
                       help="Sends a SuperAlpha brief. Claude writes a batch of selection/combo pairs that mix "
                            "different datasets, and the app simulates them."):
            quick_brief("superalpha", idea or "Design SuperAlphas from my submitted pool: diverse datasets, "
                                              "low pairwise correlation, turnover 2-40%.",
                        extra={"settings": {"region": s["region"], "universe": s["universe"], "delay": s["delay"],
                                            "selectionLimit": int(sel_lim), "selectionHandling": sel_h},
                               "selection_draft": selection, "combo_draft": combo},
                        region=s["region"], universe=s["universe"])

    with tab_mine:
        rows = store.list_alphas(kind="SUPER")
        if not rows:
            st.info("No SuperAlphas yet. Build one, or ask Claude for a batch.")
        else:
            df = rows_df(rows)
            df["selection"] = [r.get("selection") or "" for r in rows]
            df["combo"] = [r["expression"] for r in rows]
            cols = ["row", "tag", "status", "verdict", "sharpe", "fitness", "turnover %", "returns %", "2Y~", "fails",
                    "region", "universe", "selection", "combo", "error"]
            ev = st.dataframe(style_verdict(df[cols]), hide_index=True, width="stretch", on_select="rerun",
                              selection_mode="single-row", key="sup_table")
            sel = ev.selection.rows if ev and ev.selection else []
            if sel:
                detail(store.get_alpha(int(df.iloc[sel[0]]["row"])))

    with tab_ref:
        for tip in SUPER_IDEAS:
            st.markdown(f"- {tip}")
        defs = store.kv_get("operator_defs", []) or []
        if not defs:
            st.info("Sign in, then press *Refresh platform lists* on Connect to load the SELECTION and COMBO "
                    "operators your account has, with their exact syntax.")
        else:
            st.markdown("**Combo operators on your account**")
            st.dataframe(pd.DataFrame(op_reference(defs, "COMBO")), hide_index=True, width="stretch", height=280)
            st.markdown("**Selection operators on your account**")
            st.dataframe(pd.DataFrame(op_reference(defs, "SELECTION")), hide_index=True, width="stretch", height=220)


def tag_backfill_box() -> None:
    with st.container(border=True):
        prog = store.kv_get(tagging.KV_PROGRESS) or {}
        c = st.columns([3, 1.2])
        c[0].markdown(f"**Tag this app's alphas on BRAIN** as “{tagging.PLATFORM_TAG}”  \n<span class='af-muted'>"
                      "New sims are tagged automatically. This adds the tag to every alpha the app simulated before, "
                      "so BRAIN's Alphas page can filter them (Tag → Alpha Factory). Existing tags stay. No sims "
                      "are used.</span>", unsafe_allow_html=True)
        running = tagging.BACKFILL.running()
        if c[1].button("Tag them now", key="tag_all", icon=":material/sell:", width="stretch",
                       disabled=running or not auth_info()):
            tagging.BACKFILL.start(client())
            st.rerun()
        if prog.get("total"):
            done, total = prog.get("done", 0), prog["total"]
            st.progress(done / total if total else 1.0,
                        text=(f"{done:,} of {total:,} checked · {prog.get('tagged', 0):,} tagged · "
                              f"{prog.get('already', 0):,} already tagged · {prog.get('failed', 0):,} failed")
                        + ("" if prog.get("running") and running else f" · finished {prog.get('finished', '')}"))


def page_library():
    theme.page_title('My BRAIN', 'Everything you have submitted, pulled from BRAIN, so you and Claude can learn from it.')
    tag_backfill_box()
    lp = library.PULL
    c = st.columns([1.3, 1, 1, 2.2])
    pnl = c[1].checkbox("Include PnL", True, help="One request per alpha (not a sim). Needed for 2Y / after-submission "
                                                  "Sharpe and the crowding check. Cached PnL is reused next time.")
    types = c[2].multiselect("Types", ["REGULAR", "SUPER"], default=["REGULAR", "SUPER"], label_visibility="collapsed")
    if c[0].button("Pull my BRAIN library", type="primary", icon=":material/cloud_download:",
                   disabled=lp.alive() or not auth_info() or not types):
        lp.start(client(), sync().repo_factory, types=types, with_pnl=pnl)
        st.toast("Pulling in the background. You can keep working.")
    c[3].caption("Reads your submitted alphas and SuperAlphas (no simulations). The summary also goes to Claude "
                 "through the GitHub link, so Claude can learn what has worked for you.")
    library_progress()
    rows = store.get_library()
    if not rows:
        st.info("Nothing pulled yet.")
        return
    reg = [r for r in rows if r.get("type") != "SUPER"]
    sup = [r for r in rows if r.get("type") == "SUPER"]
    k = st.columns(5)
    med = lambda xs: round(statistics.median([x for x in xs if isinstance(x, (int, float))]), 2) if any(
        isinstance(x, (int, float)) for x in xs) else "-"
    k[0].metric("Submitted alphas", f"{len(reg):,}")
    k[1].metric("SuperAlphas", f"{len(sup):,}")
    k[2].metric("Median IS Sharpe", med([r.get("sharpe") for r in reg]))
    k[3].metric("Median after-submit Sharpe", med([r.get("sharpe_after_submit") for r in reg]))
    k[4].metric("Have a twin ≥ 0.7", sum(1 for r in rows if (r.get("max_corr") or 0) >= 0.7))
    tab_a, tab_s, tab_m = st.tabs(["Alphas", "SuperAlphas", "Summary"])
    with tab_a:
        f = st.columns([2, 1, 1])
        q = f[0].text_input("Search", key="lib_q", placeholder="field, operator, id…", label_visibility="collapsed")
        regs = sorted({str(r.get("region")) for r in reg})
        rg = f[1].selectbox("Region", ["(all)"] + regs, key="lib_region", label_visibility="collapsed")
        srt = f[2].selectbox("Sort", ["date_submitted", "sharpe", "fitness", "sharpe_after_submit", "max_corr"],
                             key="lib_sort", label_visibility="collapsed")
        view = [r for r in reg if (rg == "(all)" or str(r.get("region")) == rg)
                and (not q.strip() or q.strip().lower() in json.dumps(r).lower())]
        df = pd.DataFrame(view)
        cols = [x for x in ["id", "date_submitted", "region", "universe", "delay", "neutralization", "sharpe", "fitness",
                            "turnover", "sharpe_2y", "sharpe_after_submit", "max_corr", "operators", "fields", "code"]
                if x in df.columns]
        if not df.empty:
            df = df.sort_values(srt, ascending=False, na_position="last") if srt in df.columns else df
            st.dataframe(df[cols], hide_index=True, width="stretch", height=420)
    with tab_s:
        if not sup:
            st.info("No SuperAlphas pulled.")
        else:
            df = pd.DataFrame(sup)
            cols = [x for x in ["id", "date_submitted", "region", "universe", "sharpe", "fitness", "turnover",
                                "sharpe_after_submit", "selection_vars", "selection", "combo"] if x in df.columns]
            st.dataframe(df.sort_values("sharpe", ascending=False, na_position="last")[cols], hide_index=True,
                         width="stretch", height=420)
    with tab_m:
        p = DATA_DIR / "library" / "summary.md"
        st.markdown(p.read_text(encoding="utf-8") if p.exists() else "Pull once to build the summary.")


@st.fragment(run_every="2s")
def library_progress():
    lp = library.PULL
    fin = lp.state.get("finished_at") or 0
    if fin and st.session_state.get("lib_seen_finish") != fin:
        first = "lib_seen_finish" not in st.session_state
        st.session_state["lib_seen_finish"] = fin
        if not first:
            st.rerun(scope="app")       # a pull just finished: redraw the tables
    if lp.alive():
        st.session_state.setdefault("lib_seen_finish", 0)
        s = lp.state
        st.progress(min(1.0, s["done"] / s["total"]) if s.get("total") else 0.0, text=s.get("message"))
    else:
        msg = lp.state.get("message")
        if msg == "Not pulled yet.":
            saved = store.kv_get("library_state", {}) or {}
            msg = saved.get("message", msg)
            if saved.get("finished_at"):
                msg += f" ({dt.datetime.fromtimestamp(saved['finished_at']):%d %b %H:%M})"
        st.caption(msg)


def page_run():
    theme.page_title('Run', 'Multi-sim runner with a rate-limit reserve and crash-safe resume.')
    w = worker()
    cfg = w.cfg
    with st.container(border=True):
        c = st.columns(6)
        multi_ok = has_multi()
        cfg.multi_size = c[0].number_input("Alphas per request", 1, 10, int(cfg.multi_size) if multi_ok else 1,
                                           disabled=not multi_ok, help="2-10 = multi-simulation. 1 = single sims.")
        cfg.slots = c[1].number_input("Parallel requests", 1, 10, int(cfg.slots),
                                      help="How many requests run at once. BRAIN limits concurrent sims; 2-3 is safe.")
        cfg.reserve = c[2].number_input("Reserve (sims)", 0, 5000, int(cfg.reserve),
                                        help="Stop when fewer than this are left today.")
        cfg.wait_for_reset = c[3].checkbox("Wait for daily reset", cfg.wait_for_reset)
        cfg.fetch_pnl = c[4].checkbox("Fetch PnL + 2Y", cfg.fetch_pnl, help="One extra request per alpha (not a sim).")
        cfg.name_on_platform = c[5].checkbox("Name alphas on BRAIN", cfg.name_on_platform,
                                             help="Names the alpha after its tag and tags it \"Alpha Factory\" plus the batch on BRAIN, with the idea as its description. On BRAIN: Alphas page, Tag filter, Alpha Factory.")
        batches = store.list_batches()
        bsel = st.selectbox("Only run batch", ["(all queued)"] + batches,
                            index=(batches.index(cfg.batch_filter) + 1) if cfg.batch_filter in batches else 0)
        cfg.batch_filter = "" if bsel == "(all queued)" else bsel
        store.kv_set("runner_cfg", cfg.__dict__)
        b = st.columns([1, 1, 1, 1, 3])
        signed = bool(auth_info())
        stopping = w.stopping()
        if b[0].button("▶ Resume" if stopping else "▶ Start", type="primary",
                       disabled=(w.alive() and not stopping) or not signed, width="stretch",
                       help="Cancels the stop and keeps running." if stopping else None):
            store.kv_set("runner_user_stopped", False)
            w.start()
            st.rerun()
        if stopping:
            if b[1].button("⏹ Force stop", width="stretch",
                           help="Stop now without waiting for running sims. They're saved and resume on the next Start."):
                store.kv_set("runner_user_stopped", True)
                w.force_stop()
                st.rerun()
        elif b[1].button("⏸ Stop", disabled=not w.alive(), width="stretch"):
            store.kv_set("runner_user_stopped", True)   # Claude's batches won't auto-start until you press Start
            w.stop()
        if b[2].button("Requeue errors", width="stretch"):
            ids = [r["id"] for r in store.list_alphas(["ERROR", "CANCELLED"], batch=cfg.batch_filter or None)]
            store.requeue(ids)
            st.toast(f"{len(ids)} requeued")
        if b[3].button("Cancel queued", width="stretch"):
            n = w.cancel_queued(cfg.batch_filter or None)
            st.toast(f"{n} cancelled")
        if not signed:
            b[4].warning("Sign in on Connect first.")
    live_panel()


@st.fragment(run_every="2s")
def live_panel():
    st.markdown(theme.chips(status_items(), align='start'), unsafe_allow_html=True)
    w = worker()
    c = st.columns(4)
    cnt = store.counts()
    c[0].metric("Queued", cnt.get("QUEUED", 0))
    c[1].metric("Running", cnt.get("RUNNING", 0))
    c[2].metric("Done", cnt.get("DONE", 0))
    c[3].metric("Errors", cnt.get("ERROR", 0))
    (st.warning if w.state.paused_reason else st.info)(w.state.message)
    if w.state.paused_reason == "biometrics":
        st.link_button("Open face check", client().persona_url or w.state.persona_url)
        st.caption("Then click *I finished the face check* on Connect, come back and press Start.")
    active = store.list_alphas(["RUNNING", "QUEUED"], limit=300)
    if active:
        df = pd.DataFrame([{"row": r["id"], "tag": r.get("tag"), "batch": r.get("batch"), "status": r["status"],
                            "progress": r.get("progress") or 0.0, "region": r["settings"].get("region"),
                            "expression": r["expression"]} for r in active])
        st.dataframe(df, hide_index=True, width="stretch", height=260,
                     column_config={"progress": st.column_config.ProgressColumn("progress", min_value=0, max_value=1)})
    errs = store.list_alphas(["ERROR"], limit=20)
    if errs:
        with st.expander(f"Errors ({len(errs)} latest)"):
            st.dataframe(pd.DataFrame([{"row": r["id"], "tag": r.get("tag"), "error": r.get("error"),
                                        "expression": r["expression"]} for r in errs]),
                         hide_index=True, width="stretch")


def page_results():
    theme.page_title('Results', 'Find, label and compare alphas. Pick one row for details, several to compare.')
    c = st.columns([1.6, 1.1, 1.1, 1.1, 0.8])
    batches = store.list_batches()
    b = c[0].selectbox("Batch", ["(all)"] + batches, key="res_batch")
    show = c[1].selectbox("Show", ["Done", "Done + errors", "Passing only", "Candidates"], key="res_show")
    kind = c[2].selectbox("Type", ["All", "Alphas", "SuperAlphas"], key="res_kind")
    sort = c[3].selectbox("Sort by", ["row", "sharpe", "fitness", "2Y~", "turnover %"], key="res_sort")
    f = st.columns([2.2, 1.6, 1])
    query = f[0].text_input("Search", key="res_q", placeholder="field, operator, tag, alpha ID, note…",
                            label_visibility="collapsed")
    labels_all = store.all_labels()
    want_labels = f[1].multiselect("Labels", labels_all, key="res_labels", placeholder="Filter by label",
                                   label_visibility="collapsed")
    region = f[2].selectbox("Region", ["(all)"] + list(REGION_PRESETS), key="res_region", label_visibility="collapsed")
    statuses = ["DONE"] if show != "Done + errors" else ["DONE", "ERROR"]
    rows = store.list_alphas(statuses, batch=None if b == "(all)" else b,
                             kind={"Alphas": "REGULAR", "SuperAlphas": "SUPER"}.get(kind))
    if show == "Passing only":
        rows = [r for r in rows if overall(r).startswith("PASS")]
    if show == "Candidates":
        rows = [r for r in rows if r.get("candidate")]
    if region != "(all)":
        rows = [r for r in rows if (r.get("settings") or {}).get("region") == region]
    if want_labels:
        rows = [r for r in rows if set(want_labels) & set(store.row_labels(r))]
    if query.strip():
        ql = query.strip().lower()
        rows = [r for r in rows if ql in " ".join(str(r.get(k) or "") for k in
                ("tag", "alpha_id", "expression", "selection", "mechanism", "rationale", "labels", "notes",
                 "batch")).lower()]
    if not rows:
        st.info("No results match.")
        return
    df = rows_df(rows)
    if sort != "row":
        df = df.sort_values(sort, ascending=False, na_position="last")
    c[4].metric("Pass", int(df["verdict"].str.startswith("PASS").sum()), f"of {len(df)}")
    cols = ["row", "tag", "kind", "verdict", "sharpe", "fitness", "turnover %", "returns %", "drawdown %", "margin bps",
            "2Y~", "fails", "labels", "mechanism", "flag", "region", "universe", "decay", "neut", "candidate",
            "expression", "error"]
    ev = st.dataframe(style_verdict(df[cols]), hide_index=True, width="stretch", height=380,
                      on_select="rerun", selection_mode="multi-row", key="res_table")
    sel = ev.selection.rows if ev and ev.selection else []
    if not sel:
        st.caption("Click a row for details, PnL, checks and actions. Tick several rows to label them in bulk "
                   "or compare their PnL correlation.")
        return
    picked = [store.get_alpha(int(df.iloc[i]["row"])) for i in sel]
    if len(picked) == 1:
        detail(picked[0])
    else:
        bulk_panel(picked)


def bulk_panel(rows: list[dict]):
    st.divider()
    st.subheader(f"{len(rows)} selected")
    ids = [r["id"] for r in rows]
    a = st.columns([2, 1, 1, 1])
    new_label = a[0].text_input("Label", key="bulk_label", placeholder="e.g. glb-analyst, superalpha-component",
                                label_visibility="collapsed")
    if a[1].button("Add label", disabled=not new_label.strip(), width="stretch"):
        n = store.edit_labels(ids, add=[new_label])
        st.toast(f"Labelled {n}")
        st.rerun()
    if a[2].button("Remove label", disabled=not new_label.strip(), width="stretch"):
        n = store.edit_labels(ids, remove=[new_label])
        st.toast(f"Removed from {n}")
        st.rerun()
    if a[3].button("★ Mark candidates", width="stretch"):
        for r in rows:
            if r["status"] == "DONE":
                store.update_alpha(r["id"], candidate=1)
        st.rerun()
    aids = [r["alpha_id"] for r in rows if r.get("alpha_id")]
    tags = {r["alpha_id"]: (r.get("tag") or r["alpha_id"]) for r in rows if r.get("alpha_id")}
    st.markdown("**PnL correlation** (local, last ~4 years of daily PnL; BRAIN's self-correlation gate is 0.7)")
    corr = analysis.pnl_correlation(aids)
    if corr.empty:
        st.caption("Needs saved PnL for at least two of them (the runner saves it when *Fetch PnL* is on).")
    else:
        corr = corr.rename(index=tags, columns=tags)
        def shade(v):
            if pd.isna(v):
                return ""
            if v >= 0.7:
                return "background-color:rgba(229,115,115,.14);color:#E57373;font-weight:600"
            return f"background-color:rgba(91,143,209,{max(0.0, min(1.0, float(v))) * 0.40:.2f})"
        st.dataframe(corr.style.map(shade).format("{:.2f}"), width="stretch")
        hot = analysis.max_pairs(corr, 0.7)
        if hot:
            st.warning("Highly correlated pairs (pick one of each): " +
                       ", ".join(f"{x} ~ {y} ({v:.2f})" for x, y, v in hot[:6]))
        ew = analysis.equal_weight_sharpe(aids)
        if ew is not None:
            solo = [(r.get("metrics") or {}).get("sharpe") for r in rows]
            solo = [x for x in solo if x is not None]
            st.caption(f"Equal-weight mix Sharpe ≈ **{ew}** (best single: {max(solo) if solo else '-'}). "
                       "A mix well above its best member means the ideas diversify; that's what a SuperAlpha needs.")
    if st.button("Ask Claude for a SuperAlpha from these", icon=":material/join_inner:"):
        quick_brief("superalpha", "Use these alphas as the component idea for a SuperAlpha selection.",
                    extra={"components": [alpha_brief(r) for r in rows][:30]})


def _add_label(row_id: int) -> None:
    key = f"newlab_{row_id}"
    val = (st.session_state.get(key) or "").strip()
    if val:
        store.edit_labels([row_id], add=[val])
    st.session_state[key] = ""


def detail(row: dict):
    st.session_state["ai_focus"] = {"row": row.get("id"), "page": st.session_state.get("page")}
    st.divider()
    m, s = row.get("metrics") or {}, row.get("settings") or {}
    aid = row.get("alpha_id")
    h = st.columns([3, 1])
    h[0].subheader(f"{row.get('tag') or 'row ' + str(row['id'])} · {overall(row) or row['status']}")
    if aid and not is_demo():
        h[1].link_button("Open on BRAIN", f"{PLATFORM_URL}/alpha/{aid}", width="stretch")
    sup = row.get("kind") == "SUPER"
    if sup:
        st.caption("SuperAlpha · selection")
        st.code(row.get("selection") or "", language=None, wrap_lines=True)
        st.caption("combo")
    st.code(row["expression"], language=None, wrap_lines=True)
    if row.get("rationale"):
        st.caption(f"Idea: {row['rationale']}  ·  mechanism: {row.get('mechanism') or '-'}  {row.get('sign_note') or ''}")
    if row.get("error"):
        st.error(row["error"])
    k = st.columns(7)
    k[0].metric("Sharpe", m.get("sharpe"))
    k[1].metric("Fitness", m.get("fitness"))
    k[2].metric("Turnover", f"{m['turnover'] * 100:.1f}%" if m.get("turnover") is not None else "-")
    k[3].metric("Returns", f"{m['returns'] * 100:.2f}%" if m.get("returns") is not None else "-")
    k[4].metric("Drawdown", f"{m['drawdown'] * 100:.2f}%" if m.get("drawdown") is not None else "-")
    k[5].metric("Margin", f"{m['margin'] * 1e4:.1f} bps" if m.get("margin") is not None else "-")
    k[6].metric("2Y Sharpe ~", row.get("two_year_sharpe") if row.get("two_year_sharpe") is not None else "-")
    left, right = st.columns([1.6, 1])
    with left:
        pnl = load_pnl(aid) if aid else []
        if not pnl and aid and st.button("Load PnL"):
            pnl = parse_records(client().recordset(aid, "pnl"))
        if pnl:
            pdf = pd.DataFrame(pnl)
            pdf["date"] = pd.to_datetime(pdf["date"])
            st.area_chart(pdf.set_index("date")["pnl"], height=260, color="#5B8FD1")
        if aid and st.button("Yearly stats"):
            ys = parse_records(client().recordset(aid, "yearly-stats"))
            st.dataframe(pd.DataFrame(ys), hide_index=True, width="stretch")
    with right:
        st.markdown("**Platform checks**")
        ch = row.get("checks") or []
        if ch:
            st.dataframe(pd.DataFrame(ch)[[c for c in ["name", "result", "value", "limit"] if c in pd.DataFrame(ch).columns]],
                         hide_index=True, width="stretch", height=220)
        st.markdown("**Region rules (local)**")
        st.dataframe(pd.DataFrame(local_gates(m, s, row.get("kind"))), hide_index=True, width="stretch")
    a = st.columns(5)
    if a[0].button("★ Unmark candidate" if row.get("candidate") else "★ Mark candidate", disabled=row["status"] != "DONE"):
        store.update_alpha(row["id"], candidate=0 if row.get("candidate") else 1)
        st.rerun()
    if a[1].button("Queue sign-flip twin", disabled=sup):
        rid, new = store.add_alpha(sign_flip(row["expression"]), s, tag=(row.get("tag") or f"r{row['id']}") + "-flip",
                                   batch=row.get("batch") or "", mechanism=row.get("mechanism") or "",
                                   rationale="Sign-flip twin", source="results", twin_of=row["id"])
        queued_notice(int(new), int(not new), 0, row.get("batch") or "")
    if a[2].button("Full check (correlations)", disabled=not aid, help="Can take several minutes."):
        with st.spinner("BRAIN is running the submission check..."):
            res = client().check(aid, max_wait=600)
        if res.get("_error"):
            st.error(res["_error"])
        else:
            checks = (res.get("is") or {}).get("checks") or []
            store.update_alpha(row["id"], checks=checks)
            st.rerun()
    if a[3].button("Prod correlation", disabled=not aid):
        with st.spinner("Computing prod correlation..."):
            res = client().correlations(aid, "prod")
        st.write(f"Max prod correlation: **{res.get('max', '?')}**")
        recs = parse_records(res)
        if recs:
            st.dataframe(pd.DataFrame(recs), hide_index=True)
    with a[4].popover("Edit & re-queue"):
        new_sel = st.text_area("Selection", row.get("selection") or "", key=f"edit_sel_{row['id']}") if sup else ""
        new_expr = st.text_area("Combo" if sup else "Expression", row["expression"], key=f"edit_{row['id']}")
        nd = st.number_input("Decay", 0, 512, int(s.get("decay", 4)), key=f"edit_dec_{row['id']}")
        if st.button("Queue variant", key=f"edit_go_{row['id']}"):
            ns = dict(s)
            ns["decay"] = int(nd)
            _, new = store.add_alpha(new_expr, ns, tag=(row.get("tag") or "") + "-v", batch=row.get("batch") or "",
                                     mechanism=row.get("mechanism") or "", rationale=row.get("rationale") or "",
                                     source="edit", kind=row.get("kind") or "REGULAR", selection=new_sel,
                                     labels=row.get("labels") or "")
            queued_notice(int(new), int(not new), 0, row.get("batch") or "")

    if not sup and row["status"] == "DONE":
        rv = robust.robustness_variants(row["expression"], s)
        with st.expander(f"Robustness pack: {len(rv)} sims that test whether this alpha is real or tuned"):
            st.dataframe(pd.DataFrame([{"test": v["suffix"], "what it checks": v["tests"]} for v in rv]),
                         hide_index=True, width="stretch")
            st.caption("If Sharpe holds across most of these, the edge is less likely to be overfit. "
                       "A big drop in one test tells you what the alpha depends on.")
            if st.button(f"Queue the {len(rv)} robustness sims", key=f"rob_{row['id']}", icon=":material/shield:"):
                items = [{"expression": v["expression"], "settings": v["settings"],
                          "tag": (row.get("tag") or f"r{row['id']}") + "-" + v["suffix"], "mechanism": "robustness",
                          "rationale": v["tests"]} for v in rv]
                made, dup, _ = enqueue(items, (row.get("batch") or "robust") + "-robust", False, "robust")
                st.success(f"Queued {made} ({dup} already simulated). They run in batch '{(row.get('batch') or 'robust')}-robust'.")
    o = st.columns([1.6, 2.2, 1.2])
    cur = store.row_labels(row)
    opts = sorted(set(store.all_labels()) | set(cur))
    labs = o[0].multiselect("Labels", opts, default=cur, key=f"labs_{row['id']}_{row.get('labels') or ''}",
                            help="Your own folders. Filter by them on Results.")
    o[0].text_input("New label", key=f"newlab_{row['id']}", placeholder="new label, press Enter",
                    label_visibility="collapsed", on_change=_add_label, args=(row["id"],))
    if store.clean_labels(labs) != (row.get("labels") or ""):
        store.update_alpha(row["id"], labels=store.clean_labels(labs) or None)
        st.rerun()
    notes = o[1].text_area("Notes", row.get("notes") or "", key=f"notes_{row['id']}", height=100,
                           placeholder="What you learned, what to try next")
    if notes != (row.get("notes") or ""):
        store.update_alpha(row["id"], notes=notes)
        st.toast("Note saved")
    o[2].markdown("&nbsp;")
    if o[2].button("Ask Claude to improve this", type="primary", icon=":material/auto_fix_high:", width="stretch",
                   help="Sends this alpha, its numbers and failing gates to Claude. Claude replies with a small batch "
                        "of changes that test the failing gate; they simulate automatically."):
        quick_brief("improve", notes or "Improve this alpha: target the failing gate, keep the economic idea.",
                    extra={"alpha": alpha_brief(row)}, region=s.get("region") or "Claude picks",
                    universe=s.get("universe") or "Claude picks")


def page_export():
    theme.page_title('Send to Claude', 'One compact block back to Claude for the next batch.')
    batches = store.list_batches()
    c = st.columns([2, 1.3, 1])
    b = c[0].selectbox("Batch", ["(latest 50 results)"] + batches)
    incl_err = c[1].checkbox("Include errors", True)
    only_new = c[2].checkbox("Only not yet exported", False)
    statuses = ["DONE", "ERROR"] if incl_err else ["DONE"]
    rows = store.list_alphas(statuses, batch=None if b.startswith("(") else b, limit=50 if b.startswith("(") else 5000)
    exported = set(store.kv_get("exported_rows", []))
    if only_new:
        rows = [r for r in rows if r["id"] not in exported]
    rows = sorted(rows, key=lambda r: r["id"])
    if not rows:
        st.info("Nothing to export.")
        return
    text = to_claude(rows, "" if b.startswith("(") else b)
    st.caption("Click the copy icon (top-right of the box), then paste into Claude.")
    st.code(text, language=None)
    d = st.columns(3)
    d[0].download_button("Download CSV", to_csv(rows), file_name=f"brain_results_{dt.datetime.now():%Y%m%d_%H%M}.csv",
                         mime="text/csv")
    d[1].download_button("Download text", text, file_name="brain_results.txt")
    if d[2].button("Mark these as exported"):
        store.kv_set("exported_rows", sorted(exported | {r["id"] for r in rows}))
        st.toast("Marked")


def page_submit():
    theme.page_title('Submit', 'Manual only. Nothing leaves without your typed confirmation.')
    today0 = dt.datetime.now().replace(hour=0, minute=0, second=0).timestamp()
    subs = store.submissions_since(today0)
    ok_today = [x for x in subs if x["result"] == "OK"]
    sup_ok = [x for x in ok_today if (store.find_by_alpha_id(x["alpha_id"]) or {}).get("kind") == "SUPER"]
    m = st.columns(2)
    m[0].metric("Alphas submitted today (this app)", f"{len(ok_today) - len(sup_ok)} / {DAILY_SUBMIT_LIMIT}")
    m[1].metric("SuperAlphas submitted today", f"{len(sup_ok)} / {DAILY_SUPER_SUBMIT_LIMIT}")
    cands = [r for r in store.list_alphas(["DONE"]) if r.get("candidate") and not r.get("submitted")]
    if not cands:
        st.info("No candidates. Mark alphas with ★ on Results.")
        return
    labels = {f"{'[SUPER] ' if r.get('kind') == 'SUPER' else ''}{r.get('tag') or r['id']} · {r['alpha_id']} · "
              f"Sh {(r.get('metrics') or {}).get('sharpe')} · {overall(r)}": r for r in cands}
    pick = st.selectbox("Candidate", list(labels))
    row = labels[pick]
    st.code(code_text(row), language=None, wrap_lines=True)
    ch = pd.DataFrame(row.get("checks") or [])
    if not ch.empty:
        st.dataframe(ch, hide_index=True, width="stretch")
    pending = any(c.get("result") == "PENDING" for c in row.get("checks") or [])
    fails = platform_fails(row.get("checks"))
    if pending:
        st.warning("Self-correlation is still pending. Run **Full check** first.")
    if fails:
        st.error("Failing checks: " + ", ".join(fails))
    if st.button("Run full check now", help="Can take several minutes."):
        with st.spinner("Running BRAIN submission check..."):
            res = client().check(row["alpha_id"], max_wait=600)
        if res.get("_error"):
            st.error(res["_error"])
        else:
            store.update_alpha(row["id"], checks=(res.get("is") or {}).get("checks") or [])
            st.rerun()
    st.divider()
    conf = st.text_input(f"Type the alpha ID `{row['alpha_id']}` to confirm")
    disabled = conf.strip() != row["alpha_id"] or is_demo()
    if is_demo():
        st.caption("Demo mode never submits.")
    if st.button("Submit to BRAIN", type="primary", disabled=disabled):
        with st.spinner("Submitting..."):
            res = client().submit(row["alpha_id"])
        if res.get("_error"):
            store.record_submission(row["alpha_id"], row["settings"].get("region"), "ERROR: " + res["_error"])
            st.error(res["_error"])
        else:
            checks = (res.get("is") or {}).get("checks") or []
            bad = platform_fails(checks)
            result = "OK" if not bad else "FAIL: " + ",".join(bad)
            store.record_submission(row["alpha_id"], row["settings"].get("region"), result)
            if not bad:
                store.update_alpha(row["id"], submitted=1)
                st.success("Submitted.")
            else:
                st.error("BRAIN refused: " + ", ".join(bad))
            if checks:
                st.dataframe(pd.DataFrame(checks), hide_index=True)


def page_pool():
    theme.page_title('Pool', 'Where your submitted alphas sit across regions and categories.')
    if st.button("Load diversity from BRAIN", disabled=not auth_info()):
        with st.spinner("Loading..."):
            try:
                me = client().user_self() or {}
                uid = me.get("id") or "self"
                st.session_state["div"] = client().diversity(uid)
            except Exception as e:  # noqa: BLE001
                st.session_state["div"] = {"_error": str(e)}
    div = st.session_state.get("div")
    if div:
        if div.get("_error"):
            st.error(div["_error"])
        else:
            res = div.get("results") if isinstance(div, dict) else div
            try:
                st.dataframe(pd.json_normalize(res), hide_index=True, width="stretch")
            except Exception:  # noqa: BLE001
                st.json(div)
    st.subheader("What this app has simulated")
    rows = store.list_alphas(["DONE"])
    if rows:
        df = rows_df(rows)
        df["pass"] = df["verdict"].str.startswith("PASS")
        piv = df.groupby(["region", "mechanism"]).agg(sims=("row", "count"), passing=("pass", "sum"),
                                                      best_sharpe=("sharpe", "max")).reset_index()
        st.dataframe(piv, hide_index=True, width="stretch")
    else:
        st.info("Nothing simulated yet.")


def page_link():
    theme.page_title('Claude link', 'Claude sends batches and reads results here, with no copy-paste.')
    sv = sync()
    if not load_token():
        st.warning("Not set up yet. Add the repo and token at the bottom of the **Connect** page.")
    c = st.columns([1, 1, 1, 1.2])
    sv.enabled = c[0].toggle("Sync on", sv.enabled)
    sv.auto_run = c[1].toggle("Auto-run Claude's batches", sv.auto_run,
                              help="Batches Claude sends start simulating right away (if BRAIN is signed in).")
    sv.interval = c[2].number_input("Check every (s)", 15, 3600, int(sv.interval))
    sv.daily_cap = c[3].number_input("Max sims/day from Claude", 0, 10000, int(sv.daily_cap),
                                     help="Auto-run stops once Claude's batches today exceed this. Your own Start button still works.")
    sv.save_settings()
    if st.button("Sync now", type="primary", disabled=not load_token()):
        with st.spinner("Syncing with GitHub..."):
            try:
                st.success(sv.sync_once())
            except Exception as e:  # noqa: BLE001
                st.error(f"Sync failed: {e}")
    st.info(sv.message)
    st.markdown("**How it works**\n"
                "1. Tell Claude in the project chat what to research, e.g. *research this dataset on GLB*.\n"
                "2. Claude asks this app for the field list, writes a batch, and drops it in the repo.\n"
                "3. The app picks it up within a minute, pre-checks it, and simulates it.\n"
                "4. Finished results go back to the repo automatically, and Claude reads them, logs the lessons "
                "and writes the next round.\n\n"
                "Keep the black window open and BRAIN signed in. Submitting stays manual.")
    ev = [e for e in store.recent_events(200) if any(k in e["msg"] for k in ("Imported batch", "Command", "Sync"))]
    if ev:
        st.subheader("Recent exchanges")
        df = pd.DataFrame(ev[:30])
        df["time"] = pd.to_datetime(df["ts"], unit="s").dt.tz_localize("UTC").dt.tz_convert(None)
        st.dataframe(df[["time", "level", "msg"]], hide_index=True, width="stretch")

    st.divider()
    update_panel()


def update_source():
    return updater.source(gh_repo())


def update_panel() -> None:
    """Version check, one-click update, and the automatic-update switch."""
    theme.section("App updates")
    src = update_source()
    us = updater.settings()
    c = st.columns([1.2, 1.2, 1.6])
    c[0].metric("Installed", __version__)
    latest = us.get("latest") or "—"
    c[1].metric("Newest", latest)
    on = c[2].toggle("Install updates automatically", us.get("on", True), key="au_on",
                     help="Checks every 15 minutes. A new version installs and restarts the app by itself; running "
                          "sims resume after the restart.")
    if on != us.get("on", True):
        updater.set_on(on)
        st.rerun()
    if telemetry.GOATCOUNTER_CODE:
        tl = telemetry.settings()
        t_on = st.toggle("Count me as an active user", tl.get("on", True), key="tl_on",
                         help="Once a day the app tells the developer's private counter 'one copy is in use today' "
                              "with the app version. No login, no alphas, no results, no name.")
        if t_on != tl.get("on", True):
            telemetry.set_on(t_on)
    if src is None:
        st.caption("No update source set in update.json, so this copy can't look for updates.")
        return
    if us.get("last_check"):
        when = time.strftime("%d %b %H:%M", time.localtime(us["last_check"]))
        st.caption(f"Last checked {when}." + (f" Error: {us['error']}" if us.get("error") else ""))
    b = st.columns(3)
    if b[0].button("Check now", key="au_check", icon=":material/refresh:"):
        updater.AUTO.check(update_source, __version__)
        st.rerun()
    if updater.is_newer(us.get("latest"), __version__):
        st.warning(f"Version {us['latest']} is available.", icon=":material/system_update:")
        if b[1].button("Update and restart", type="primary", key="au_go", icon=":material/download:"):
            with st.spinner("Downloading..."):
                msg = apply_update(src)
            st.success(msg + " Restarting in 3 seconds; the page reconnects by itself.")
            time.sleep(3)
            updater.restart_now(resume=RT["worker"].alive())
        if worker().alive():
            st.caption("Safe while sims are running: each sim's BRAIN link is saved and resumes after the restart.")
    elif us.get("latest"):
        st.success("You're up to date.", icon=":material/check_circle:")


def update_banner() -> None:
    us = updater.settings()
    if us.get("on", True) or not updater.is_newer(us.get("latest"), __version__):
        return
    with st.container(border=True):
        c = st.columns([4, 1])
        c[0].markdown(f"**Version {us['latest']} is ready.** One click installs it; running sims carry on.")
        c[1].button("Update", type="primary", on_click=go, args=("Setup",), key="upd_banner", width="stretch")


def page_log():
    theme.page_title('Log', 'Everything the engine did, newest first.')
    ev = store.recent_events(300)
    if ev:
        df = pd.DataFrame(ev)
        df["time"] = pd.to_datetime(df["ts"], unit="s").dt.tz_localize("UTC").dt.tz_convert(None)
        st.dataframe(df[["time", "level", "msg"]], hide_index=True, width="stretch", height=600)


# ---------------------------------------------------------------------------
# Template sweep (v3.1): one alpha with blanks -> every field of a dataset
# ---------------------------------------------------------------------------
SWEEP_EXAMPLES = {
    "One blank": "rank(ts_delta(x, 20))",
    "Signal vs own history": "ts_zscore(x, 120)",
    "Two blanks (mixed signals)": "rank(ts_rank(x, 60)) - rank(ts_rank(y, 60))",
    "Signal gated by another field": "trade_when(rank(y) > 0.5, rank(ts_delta(x, 20)), -1)",
    "Named blanks": "group_rank(ts_zscore({signal}, 60), industry) * rank({quality})",
}


def _sweep_load(region: str, s: dict, ds: str, key: str) -> list[dict]:
    """Fields for a dataset: cached locally, otherwise fetched from BRAIN (no simulations used)."""
    cached = [f for f in store.get_fields(region, dataset_id=ds)] if ds else []
    if cached:
        return cached
    fl = client().data_fields(region, s["universe"], s["delay"], dataset_id=ds)
    store.upsert_fields(region, s["universe"], s["delay"], fl)
    return fl


def _sweep_fixed_fields(expr: str, blanks: list[str], region: str, s: dict) -> set[str]:
    """Fields typed into the template itself (not blanks). Looks up any that aren't loaded yet on BRAIN
    (search, no sims) so the pre-check knows them. Returns the ones BRAIN still doesn't know, which are
    shown as a warning but don't block the sweep."""
    from factory.config import GROUPING_FIELDS
    fixed = [f for f in analyze(sweep.fill(expr, {b: "1" for b in blanks})).fields
             if f.lower() not in GROUPING_FIELDS and f not in blanks]
    if not fixed:
        return set()
    idx = store.field_index(region)
    todo = [f for f in fixed if f not in idx]
    for f in todo:
        key = f"sw_lookup_{region}_{s.get('universe')}_{f}"
        if key in st.session_state:
            continue
        st.session_state[key] = True
        try:
            hits = [h for h in client().data_fields(region, s["universe"], s["delay"], search=f) if h.get("id") == f]
            if hits:
                store.upsert_fields(region, s["universe"], s["delay"], hits)
        except Exception:  # noqa: BLE001
            pass
    idx = store.field_index(region)
    left = {f for f in fixed if f not in idx}
    if left:
        st.warning("These fields typed in your template aren't in BRAIN's field list for "
                   f"{region} {s.get('universe')} D{s.get('delay')}: " + ", ".join(f"`{f}`" for f in sorted(left))
                   + ". The alphas are still built, but check the spelling: BRAIN will reject them if the name is wrong.")
    elif todo:
        st.caption(f"Found the {len(todo)} field(s) typed in your template on BRAIN: " + ", ".join(f"`{f}`" for f in todo) + ".")
    return left


def page_sweep():
    theme.page_title("Template sweep", "Paste one alpha, leave blanks, and test it with every field of a dataset.")
    st.markdown('<div class="af-muted">Write <b>x</b> where a field should go (add <b>y</b> and <b>z</b> for more '
                'blanks, or name them like <code>{signal}</code>). Pick the dataset for each blank, type how many to '
                'simulate, and the app picks that many new alphas (no repeats) and queues them.'
                '</div>', unsafe_allow_html=True)

    theme.section("1 · Your template")
    ex = st.pills("Start from an example", list(SWEEP_EXAMPLES), key="sw_ex", label_visibility="collapsed")
    if ex and st.session_state.get("sw_ex_last") != ex:
        st.session_state["sw_expr"] = SWEEP_EXAMPLES[ex]
        st.session_state["sw_ex_last"] = ex
    expr = st.text_area("Alpha with blanks", key="sw_expr", height=90,
                        placeholder="e.g. rank(ts_delta(x, 20)) - rank(ts_rank(y, 60))")
    blanks = sweep.find_blanks(expr)
    if not expr.strip():
        return
    if not blanks:
        st.warning("No blanks found. Put x (and y, z) where the fields should go, e.g. rank(ts_delta(x, 20)).")
        return
    st.success(f"Blanks found: {', '.join(blanks)}")

    theme.section("2 · Settings")
    s = settings_form("sw", st.session_state.get("last_region", "USA"))
    region = s["region"]

    theme.section("3 · Fields for each blank")
    same = len(blanks) > 1 and st.toggle("Use the same dataset for every blank", value=False, key="sw_same",
                                         help="Off = mixed signals: each blank can come from a different dataset.")
    choices: dict[str, list[str]] = {}
    missing: list[str] = []
    for i, b in enumerate(blanks):
        with st.container(border=True):
            st.markdown(f"**Blank `{b}`**")
            c = st.columns([1.6, 1.3, 1.1, 1.0])
            if same and i > 0:
                ds = st.session_state.get(f"sw_ds_{blanks[0]}", "")
                c[0].text_input("Dataset ID", value=ds, disabled=True, key=f"sw_ds_view_{b}")
            else:
                ds = c[0].text_input("Dataset ID", key=f"sw_ds_{b}", placeholder="a dataset ID")
            types = c[1].multiselect("Field types", ["MATRIX", "VECTOR"], default=["MATRIX", "VECTOR"], key=f"sw_ty_{b}",
                                     help="Both by default. The app reads each field's type itself: matrix fields go in "
                                          "as they are, vector fields are wrapped in vec_avg first.")
            cov = c[2].slider("Min coverage", 0.0, 1.0, 0.3, 0.05, key=f"sw_cov_{b}",
                              help="Skips fields that cover less of the universe. Backfill fills the gaps.")
            back = c[3].selectbox("Backfill", [0, 20, 60, 120, 252], index=2, key=f"sw_bf_{b}",
                                  help="Wraps each field in ts_backfill(field, N) to fill gaps. 0 = off.")
            f1, f2 = st.columns(2)
            search = f1.text_input("Only fields containing (optional, comma-separated)", key=f"sw_inc_{b}",
                                   placeholder="e.g. eps, revision")
            excl = f2.text_input("Skip fields containing (optional)", key=f"sw_exc_{b}", placeholder="e.g. std, count")
            if not ds.strip():
                st.caption("Enter a dataset ID and press Enter.")
                missing.append(f"blank **{b}** needs a dataset ID (type it and press Enter)")
                continue
            try:
                fields = _sweep_load(region, s, ds.strip(), b)
            except Exception as e:  # noqa: BLE001
                why = ("you're not signed in to BRAIN: sign in on **Connect** first" if not auth_info()
                       else f"BRAIN said: {e}")
                st.error(f"Couldn't load the fields of {ds.strip()}: {why}.")
                missing.append(f"blank **{b}**: the fields of `{ds.strip()}` didn't load")
                continue
            if not fields:
                st.warning(f"No fields found for `{ds.strip()}` in {region}. Check the dataset ID, region and universe.")
                missing.append(f"blank **{b}**: `{ds.strip()}` has no fields in {region}")
                continue
            picked = sweep.filter_fields(fields, tuple(types), cov, search, excl)
            exprs = [sweep.field_expr(f, "vec_avg", back) for f in picked]
            choices[b] = exprs
            fr = sweep.filter_report(fields, tuple(types), cov, search, excl)
            kinds = f"{fr['MATRIX']} matrix, {fr['VECTOR']} vector" + (f", {fr['other']} other (not usable)" if fr["other"] else "")
            drops = [f"{fr['coverage']} below {cov:.0%} coverage" if fr["coverage"] else "",
                     f"{fr['type']} of an unticked type" if fr["type"] - fr["other"] > 0 else "",
                     f"{fr['search']} by the contains/skip words" if fr["search"] else ""]
            drops = [d for d in drops if d]
            line = (f"**{len(picked)} of {len(fields)} fields will be used** ({kinds}; vector fields are averaged "
                    f"with vec_avg automatically).")
            if drops:
                line += " Left out: " + ", ".join(drops) + "."
            (st.caption if picked else st.warning)(line + ("" if picked else " Lower Min coverage or clear the word filters."))
            if not picked:
                missing.append(f"blank **{b}**: no field of `{ds.strip()}` passes the filters")
            if picked:
                with st.expander(f"See the {len(picked)} fields"):
                    st.dataframe(pd.DataFrame([{"field": f["id"], "type": f.get("type"), "coverage": f.get("coverage"),
                                                "alphas": f.get("alpha_count"), "description": (f.get("description") or "")[:90]}
                                               for f in picked]), hide_index=True, width="stretch", height=240)

    if len(choices) < len(blanks):
        theme.section("4 · How many to simulate")
        st.warning("The **Queue** and **Queue and run** buttons appear here once every blank has fields. Still needed: "
                   + "; ".join(missing or ["a dataset for every blank"]) + ".")
        return
    unresolved = _sweep_fixed_fields(expr, blanks, region, s)
    theme.section("4 · How many to simulate")
    c = st.columns([1.3, 1.6])
    n_want = c[0].number_input("How many to simulate", 1, 2000, 50, 10, key="sw_n",
                               help="The app picks this many new alphas by itself: no ticking needed.")
    batch = c[1].text_input("Batch name", f"sweep-{dt.datetime.now():%m%d-%H%M}", key="sw_batch")
    known = store.known_hashes()
    why_bad: list[str] = []

    def _ok(e: str) -> bool:
        an = precheck(e, region, None, None)
        errs = [x for x in an.errors if not any(x.startswith(f + ":") for f in unresolved)]
        if errs and len(why_bad) < 3:
            why_bad.append(f"`{e[:90]}`: {'; '.join(errs)[:160]}")
        return not errs

    res = sweep.pick(expr, choices, int(n_want), distinct=True,
                     skip=lambda e: store.alpha_hash(e, s) in known, ok=_ok)
    picked = res["picked"]
    if not picked:
        if res["known"]:
            st.info(f"Every combination has already been simulated ({res['known']}). Add a dataset or loosen the filters.")
        elif res["bad"]:
            st.warning(f"All {res['bad']} alphas fail the basic check, so none were built. Examples:\n\n"
                       + "\n\n".join(f"- {w}" for w in why_bad) + "\n\nFix the template (or tell Claude what this says).")
        else:
            st.info("No alphas to build. Lower Min coverage or clear the word filters in section 3.")
        return
    extra = []
    if res["known"]:
        extra.append(f"{res['known']} already simulated, skipped")
    if res["bad"]:
        extra.append(f"{res['bad']} failed the pre-check, skipped")
    short = f" Only {len(picked)} new ones exist." if len(picked) < int(n_want) else ""
    st.markdown(f"**{len(picked)} new alphas ready** from {res['total']:,} combinations"
                + (f" ({'; '.join(extra)})" if extra else "") + f".{short}")
    if why_bad:
        with st.expander("Why some were skipped"):
            st.markdown("\n".join(f"- {w}" for w in why_bad))
    st.caption("No field repeats inside an alpha, no expression twice, and every field is used once before any "
               "is used again. Press Queue again later to get the next set.")
    with st.expander(f"Preview the {len(picked)} alphas"):
        st.dataframe(pd.DataFrame([{"tag": sweep.short_tag("SW", i, m), "expression": e}
                                   for i, (e, m) in enumerate(picked, 1)]),
                     hide_index=True, width="stretch", height=300)
    left = sims_left_text()
    b1, b2, _ = st.columns([1.2, 1.4, 2])
    go_q = b1.button(f"Queue {len(picked)}", type="primary", icon=":material/playlist_add:", width="stretch",
                     key="sw_go_q")
    go_run = b2.button(f"Queue {len(picked)} and run", disabled=not auth_info(), icon=":material/play_arrow:",
                       width="stretch", key="sw_go_run")
    if not auth_info():
        st.caption("**Queue and run** is greyed out until you sign in to BRAIN on **Connect**. Queue works without it.")
    twin_note = " Sign-flip twins are added in this region, so each alpha costs two sims." if region in SIGN_FLIP_REGIONS else ""
    st.caption(f"Each alpha is one simulation. Sims left today: {left}.{twin_note}")
    if go_q or go_run:
        items = [{"expression": e, "settings": s, "tag": sweep.short_tag("SW", i, m),
                  "mechanism": "template sweep", "rationale": f"Template: {expr}"}
                 for i, (e, m) in enumerate(picked, 1)]
        made, dup, tw = enqueue(items, batch, region in SIGN_FLIP_REGIONS, "sweep")
        st.session_state["last_region"] = region
        if go_run and not worker().alive():
            store.kv_set("runner_user_stopped", False)
            worker().start()
        st.rerun()


# ---------------------------------------------------------------------------
# PowerPool generator (v3.2)
# ---------------------------------------------------------------------------
PP_NAMES = {"own_extreme": "Near its own high", "change_z": "Big change for this stock", "accel": "Trend speeding up",
            "persistence": "Keeps improving", "smooth_z": "Smoothed vs own history", "peer_level": "Better than peers",
            "event": "Trade on updates only", "stability": "Stable metric", "spread": "Gap between two fields",
            "ratio": "One field per unit of another", "residual": "What's new beyond another field",
            "gated": "Signal only when attention is high", "weighted": "Signal where uncertainty is low"}


def page_powerpool():
    theme.page_title("PowerPool generator", "One dataset in, up to 500 simple Power Pool hypotheses out, ready to simulate.")
    st.markdown('<div class="af-muted">Every alpha stays inside Power Pool limits (8 operators, 3 fields) and gets the '
                '100+ character description BRAIN asks for. You still review and submit by hand.</div>',
                unsafe_allow_html=True)
    theme.section("1 · This month's theme and settings")
    c = st.columns([2, 3])
    fd = feed.load()
    det = (fd.get("pp_theme") or {}).get("theme", "")
    st.session_state.setdefault("pp_theme", det)
    pp_theme = c[0].text_input("Power Pool theme (optional)", key="pp_theme", placeholder="e.g. Analyst, Sentiment")
    c[1].caption((f"Filled in from your BRAIN announcements ({fd.get('fetched', '')}). " if det else
                  "Press Refresh on the BRAIN feed page to fill this in from your announcements. ")
                 + "Pure Power Pool alphas must match the month's theme. Use a dataset from that theme below.")
    s = settings_form("pp", st.session_state.get("last_region", "USA"))
    region = s["region"]
    tds = [d for d in fd.get("theme_datasets", []) if d.get("region") == region]
    if tds:
        st.caption(f"Theme datasets in {region}: " + ", ".join(f"`{d['id']}` {d['name']}" for d in tds[:12]))

    theme.section("2 · Dataset")
    c = st.columns([1.6, 1.1, 1.6, 1.6])
    ds_txt = c[0].text_input("Dataset ID(s)", key="pp_ds", placeholder="dataset ID (comma for several)")
    cov = c[1].slider("Min coverage", 0.0, 1.0, 0.6, 0.05, key="pp_cov")
    inc = c[2].text_input("Only fields containing", key="pp_inc", placeholder="optional, e.g. eps, revision")
    exc = c[3].text_input("Skip fields containing", key="pp_exc", placeholder="optional, e.g. std")
    fields: list[dict] = []
    for ds in [d.strip() for d in ds_txt.split(",") if d.strip()]:
        try:
            fields += _sweep_load(region, s, ds, "pp")
        except Exception as e:  # noqa: BLE001
            st.error(f"Couldn't load fields for {ds}: {e}")
    fields = sweep.filter_fields(fields, ("MATRIX", "VECTOR"), cov, inc, exc)
    if not ds_txt.strip():
        st.info("Enter a dataset ID to start.")
        return
    st.caption(f"{len(fields)} usable fields.")
    if not fields:
        return

    theme.section("3 · How many, and which ideas")
    c = st.columns([1.2, 1.4, 1.4])
    count = c[0].number_input("How many alphas", 10, powerpool.MAX_PER_RUN, 50, 10, key="pp_count",
                              help="Start with 50: see which ideas work, then run more of those.")
    source = c[1].radio("Who writes them", ["Built-in ideas", "AI", "Both"], horizontal=True, key="pp_src",
                        help="AI needs a provider in AI settings. Built-in ideas cost nothing.")
    both = c[2].checkbox("Also test the opposite sign when direction is unclear", False, key="pp_both",
                         help="Doubles the sims for those ideas. Leave off and flip only what looks promising.")
    keys = st.multiselect("Ideas to use", list(PP_NAMES), default=list(PP_NAMES), format_func=lambda k: PP_NAMES[k],
                          key="pp_keys")
    if st.button("Generate hypotheses", type="primary", icon=":material/auto_awesome:", key="pp_gen"):
        hyps: list[dict] = []
        n_builtin = int(count) if source == "Built-in ideas" else (0 if source == "AI" else int(count) // 2)
        if n_builtin:
            for h in powerpool.generate(fields, n_builtin, skeleton_keys=keys, theme=pp_theme,
                                        seed=int(time.time()) % 10_000, both_signs=both):
                hyps.append({"tag": h.tag, "expression": h.expression, "mechanism": h.mechanism,
                             "rationale": h.description, "sign_note": h.sign_note})
        n_ai = int(count) - n_builtin
        if n_ai:
            if not ai.ready():
                st.warning("AI isn't set up yet (AI settings), so only built-in ideas were made.")
            else:
                n_ai = min(n_ai, 100)
                with st.spinner(f"AI is writing {n_ai} hypotheses…"):
                    for start in range(0, n_ai, 25):
                        k = min(25, n_ai - start)
                        try:
                            reply = ai.chat([{"role": "user", "content": powerpool.ai_prompt(
                                fields, k, pp_theme, region, s["universe"])}])
                        except ai.AIError as e:
                            st.error(str(e))
                            break
                        for j, p_ in enumerate(parse_import(ai.extract_jsonl(reply)) or []):
                            hyps.append({"tag": f"PPAI{start + j + 1:03d}", "expression": p_.expression,
                                         "mechanism": p_.mechanism or "AI", "rationale": p_.rationale, "sign_note": p_.sign_note})
        st.session_state["pp_hyps"] = hyps
    hyps = st.session_state.get("pp_hyps") or []
    if not hyps:
        return

    theme.section("4 · Review and queue")
    rows = []
    for h in hyps:
        an = precheck(h["expression"], region, powerpool.PP_OP_CAP, powerpool.PP_FIELD_CAP)
        ok = an.status != "ERROR" and len(h.get("rationale") or "") >= 100
        rows.append({"add": ok, "tag": h["tag"], "idea": h["mechanism"], "check": an.status if ok else "FIX",
                     "ops": an.op_count, "expression": h["expression"], "flag": h.get("sign_note", ""),
                     "description": h.get("rationale", "")})
    df = pd.DataFrame(rows)
    st.markdown(f"**{len(rows)} hypotheses.** {int(df['add'].sum())} pass the Power Pool pre-check. "
                "Ideas are mixed so one mechanism can't fill the run.")
    ed = st.data_editor(df, hide_index=True, width="stretch", height=380, key=f"pp_ed_{len(rows)}_{hash(rows[0]['expression'])}",
                        column_config={"add": st.column_config.CheckboxColumn("add", width="small"),
                                       "expression": st.column_config.TextColumn("expression", width="large"),
                                       "description": st.column_config.TextColumn("description", width="medium")},
                        disabled=["tag", "idea", "check", "ops", "expression", "flag", "description"])
    sel = [i for i, v in enumerate(ed["add"]) if v]
    c = st.columns([1.6, 1.1, 1.4, 1.6])
    batch = c[0].text_input("Batch name", f"pp-{(pp_theme or 'run').lower().replace(' ', '')[:12]}-{dt.datetime.now():%m%d-%H%M}",
                            key="pp_batch")
    go_q = c[1].button(f"Queue {len(sel)}", disabled=not sel, icon=":material/playlist_add:", width="stretch",
                       type="primary")
    go_run = c[2].button(f"Queue {len(sel)} and run", disabled=not sel or not auth_info(), icon=":material/play_arrow:",
                         width="stretch")
    c[3].caption(f"Sims left today: {sims_left_text()}")
    if go_q or go_run:
        items = [{"expression": rows[i]["expression"], "settings": s, "tag": rows[i]["tag"],
                  "mechanism": rows[i]["idea"], "rationale": rows[i]["description"], "sign_note": rows[i]["flag"]}
                 for i in sel]
        made, dup, _ = enqueue(items, batch, region in SIGN_FLIP_REGIONS, "powerpool")
        ids = [r["id"] for r in store.list_alphas(batch=batch, limit=5000)]
        store.edit_labels(ids, add=["powerpool"] + ([pp_theme.strip().lower()] if pp_theme.strip() else []))
        st.session_state["last_region"] = region
        msg = f"Queued {made} ({dup} already simulated before, skipped). Labelled 'powerpool'."
        if go_run and not worker().alive():
            store.kv_set("runner_user_stopped", False)
            worker().start()
            msg += " The runner has started."
        st.success(msg + " After the sims, check Power Pool correlation (< 0.5) on the best ones before submitting.")


# ---------------------------------------------------------------------------
# Insights (v3.3): performance tracking + correlation screen
# ---------------------------------------------------------------------------
def page_insights():
    theme.page_title("Insights", "What's working for you, and which passers are safe on correlation.")
    days = st.segmented_control("Period", [7, 30, 90, 365], default=30, format_func=lambda d: f"{d} days",
                                key="ins_days") or 30
    rows = store.list_alphas(["DONE"], limit=20000)
    perf = robust.performance(rows, days=int(days))
    subs = store.submissions_since(time.time() - int(days) * 86400)
    k = st.columns(4)
    k[0].metric("Simulations", f"{perf['sims']:,}")
    k[1].metric("Passed every gate", f"{perf['passes']:,}")
    k[2].metric("Pass rate", f"{perf['pass_rate']:.1%}")
    k[3].metric("Submitted (from this app)", len(subs))
    if not perf["sims"]:
        st.info("No finished simulations in this period yet.")
    else:
        theme.section("Simulations per day")
        dd = pd.DataFrame(perf["per_day"]).set_index("day")
        st.bar_chart(dd[["sims", "passes"]], height=220, stack=False)
        c1, c2 = st.columns(2)
        fmt = {"pass rate": st.column_config.ProgressColumn("pass rate", min_value=0, max_value=1, format="percent")}
        with c1:
            theme.section("By idea (mechanism)")
            st.dataframe(pd.DataFrame(perf["mechanism"]), hide_index=True, width="stretch", height=300, column_config=fmt)
        with c2:
            theme.section("By dataset")
            st.dataframe(pd.DataFrame(perf["dataset"]), hide_index=True, width="stretch", height=300, column_config=fmt)
        theme.section("By region")
        st.dataframe(pd.DataFrame(perf["region"]), hide_index=True, width="stretch", column_config=fmt)
        st.caption("Put more sims into the ideas and datasets with the highest pass rate, and stop feeding the ones "
                   "with many sims and no passes.")

    theme.section("Correlation screen")
    passers = [r for r in rows if overall(r).startswith("PASS") and r.get("alpha_id") and not r.get("submitted")]

    def corr_state(r):
        cs = {c.get("name"): c for c in r.get("checks") or []}
        sc, pc = cs.get("SELF_CORRELATION") or {}, cs.get("PROD_CORRELATION") or {}
        if not sc and not pc:
            return "not checked"
        if "FAIL" in (sc.get("result"), pc.get("result")):
            return "too correlated"
        if "PENDING" in (sc.get("result"), pc.get("result")):
            return "pending"
        return "clear"
    tbl = pd.DataFrame([{"tag": r.get("tag"), "alpha_id": r["alpha_id"], "sharpe": (r.get("metrics") or {}).get("sharpe"),
                         "fitness": (r.get("metrics") or {}).get("fitness"), "region": (r.get("settings") or {}).get("region"),
                         "correlation": corr_state(r), "_id": r["id"]} for r in passers])
    if tbl.empty:
        st.info("No unsubmitted passers yet. They show up here after a sim clears every gate.")
        return
    todo = tbl[tbl["correlation"].isin(["not checked", "pending"])]
    st.markdown(f"**{len(tbl)} passers.** {int((tbl['correlation'] == 'clear').sum())} clear, "
                f"{int((tbl['correlation'] == 'too correlated').sum())} too correlated, {len(todo)} still to check.")
    st.dataframe(tbl.drop(columns=["_id"]).sort_values("sharpe", ascending=False), hide_index=True, width="stretch",
                 height=280)
    n = st.number_input("How many to check now", 1, 20, min(5, max(1, len(todo))), key="ins_n",
                        help="BRAIN's correlation check takes up to a few minutes each and is rate-limited per hour.")
    if st.button(f"Check correlation for the top {int(n)} unchecked", disabled=todo.empty or not auth_info(),
                 icon=":material/hub:"):
        pick = todo.sort_values("sharpe", ascending=False).head(int(n))
        bar = st.progress(0.0, text="Starting…")
        for j, (_, r) in enumerate(pick.iterrows(), 1):
            bar.progress((j - 1) / len(pick), text=f"Checking {r['tag']} ({r['alpha_id']})…")
            res = client().check(r["alpha_id"], max_wait=300)
            if not res.get("_error"):
                store.update_alpha(int(r["_id"]), checks=(res.get("is") or {}).get("checks") or [])
        bar.progress(1.0, text="Done.")
        st.rerun()


# ---------------------------------------------------------------------------
# Appearance (v3.1): 10 colour themes + custom accent
# ---------------------------------------------------------------------------
def page_appearance():
    theme.page_title("Appearance", "Pick a colour theme. It changes instantly and is saved on this computer.")
    cur = store.kv_get("theme", theme.DEFAULT_THEME)
    names = list(theme.THEMES)
    for row in range(0, len(names), 5):
        cols = st.columns(5)
        for col, name in zip(cols, names[row:row + 5]):
            with col:
                st.markdown(theme.swatch(name, name == cur), unsafe_allow_html=True)
                if st.button(("✓ " if name == cur else "") + name, key=f"th_{name}", width="stretch",
                             type="primary" if name == cur else "secondary"):
                    store.kv_set("theme", name)
                    store.kv_set("theme_accent", "")
                    st.rerun()
                st.caption(theme.THEMES[name]["note"])
    theme.section("Custom accent")
    c = st.columns([1, 1, 3])
    acc_saved = store.kv_get("theme_accent", "") or theme.THEMES.get(cur, theme.THEMES[theme.DEFAULT_THEME])["accent"]
    acc = c[0].color_picker("Accent colour", acc_saved, key="th_acc")
    if c[1].button("Apply accent", key="th_acc_apply", width="stretch"):
        store.kv_set("theme_accent", acc)
        st.rerun()
    c[2].caption("Keeps the theme's background and swaps the highlight colour (buttons, selected menu item, links).")
    theme.section("Market background")
    on = st.toggle("Moving charts and world exchange tape", store.kv_get("bg_market", True), key="th_bg",
                   help="One-year lines of the S&P 500, Nikkei 225 and FTSE 100, recent S&P 500 candles, and a strip of "
                        "18 exchanges with local time, open/closed state (regular hours, holidays not included) and "
                        "each benchmark index's level and daily move. Index data comes from Yahoo Finance, usually "
                        "about 15 minutes delayed, refreshed every 5 minutes. Turn it off on a slow laptop.")
    if on != store.kv_get("bg_market", True):
        store.kv_set("bg_market", on)
        st.rerun()


# ---------------------------------------------------------------------------
# AI (v3.1): settings + directory, chat page, docked prompt bar
# ---------------------------------------------------------------------------
def ai_context(use_results: bool, use_pool: bool) -> str:
    parts = []
    if use_results:
        batches = store.list_batches()
        if batches:
            b = batches[0]
            rows = store.list_alphas(status=["DONE", "ERROR"], batch=b, limit=60)
            if rows:
                parts.append(f"Latest results (batch {b}):\n" + to_claude(rows, b))
    if use_pool:
        lib = store.get_library()
        if lib:
            parts.append(library.summary_md(lib))
    return "\n\n".join(parts)


def ai_send(prompt: str) -> None:
    msgs = st.session_state.setdefault("ai_msgs", [])
    msgs.append({"role": "user", "content": prompt})
    ctx = ai_context(st.session_state.get("ai_ctx_results", False), st.session_state.get("ai_ctx_pool", False))
    try:
        reply = ai.chat(msgs, context=ctx)
    except ai.AIError as e:
        reply = f"⚠️ {e}"
    msgs.append({"role": "assistant", "content": reply})


def quick_context(page: str, use_alpha: bool, use_results: bool, use_pool: bool) -> str:
    """What the Ask AI button sends: the app guide, this page's help, the alpha open on this page, results, pool."""
    from factory import guide
    parts = ["How the app works (answer app questions from this):\n" +
             "\n\n".join(f"## {t}\n{m}" for t, m in guide.GUIDE),
             f"The user is on the page: {page}\n{HELP.get(page, '')}"]
    foc = st.session_state.get("ai_focus_last") or {}
    if use_alpha and foc.get("row") and foc.get("page") == page:
        r = store.get_alpha(int(foc["row"]))
        if r:
            parts.append("The alpha open on this page (metrics, settings, failing checks):\n" + to_claude([r], r.get("batch") or ""))
    extra = ai_context(use_results, use_pool)
    if extra:
        parts.append(extra)
    return "\n\n".join(parts)


@st.dialog("Ask AI", width="large")
def quick_ask(page: str) -> None:
    s = ai.effective_settings()
    prov = ai.PROVIDERS.get(s.get("provider"))
    if not prov or not ai.ready(s):
        st.warning("Connect an AI first: add a key and pick a model in **AI settings** (free options are listed there).")
        if st.button("Open AI settings", icon=":material/key:"):
            st.session_state["page"] = "AI settings"
            st.rerun()
        return
    st.caption(f"Ask anything: how to use a page, why an alpha fails, ideas for a dataset, or a general question. "
               f"Using {prov.name}" + ("" if prov.id == "free" else f" · {s.get('model')}") + ".")
    if prov.id == "free":
        st.caption("🛡️ The built-in free AI is a public service that may log questions, so the open alpha's code is "
                   "only sent if you tick the box. For sharper, private answers add your own key in AI settings.")
    foc = st.session_state.get("ai_focus_last") or {}
    has_alpha = bool(foc.get("row")) and foc.get("page") == page
    q = st.text_area("Your question", key="qa_q", height=110, label_visibility="collapsed",
                     placeholder="e.g. Why does this alpha fail the IS ladder, and what one change should I test?")
    c = st.columns(3)
    use_alpha = c[0].checkbox("Include the open alpha", value=has_alpha and prov.id != "free", disabled=not has_alpha,
                              key="qa_alpha",
                              help="The alpha you clicked on this page: metrics, settings and failing checks.")
    use_res = c[1].checkbox("Latest results", value=False, key="qa_res")
    use_pool = c[2].checkbox("My submitted pool", value=False, key="qa_pool",
                             help="Needs a library pull (My BRAIN). Adds the pool summary.")
    if st.button("Ask", type="primary", icon=":material/auto_awesome:", disabled=not (q or "").strip()):
        msgs = st.session_state.setdefault("qa_msgs", [])
        msgs.append({"role": "user", "content": q.strip()})
        with st.spinner("Thinking..."):
            try:
                reply = ai.chat(msgs[-8:], context=quick_context(page, use_alpha, use_res, use_pool))
            except ai.AIError as e:
                reply = f"⚠️ {e}"
        msgs.append({"role": "assistant", "content": reply})
    msgs = st.session_state.get("qa_msgs", [])
    for m in reversed(msgs[-6:]):
        with st.container(border=True):
            st.caption("You" if m["role"] == "user" else "AI")
            st.markdown(m["content"])
    if msgs:
        b = st.columns(2)
        if b[0].button("Clear", icon=":material/delete_sweep:", width="stretch"):
            st.session_state["qa_msgs"] = []
            st.rerun(scope="fragment")
        if b[1].button("Continue on the Ask AI page", icon=":material/open_in_new:", width="stretch"):
            st.session_state.setdefault("ai_msgs", []).extend(msgs)
            st.session_state["qa_msgs"] = []
            st.session_state["page"] = "Ask AI"
            st.rerun()


def prompt_bar(container) -> None:
    """Header prompt: Enter sends the question to the Ask AI page (no page jump, works on every page)."""
    with container.form("dock_form", clear_on_submit=True, border=False):
        a, b = st.columns([5, 1.25], vertical_alignment="center", gap="small")
        q = a.text_input("Ask AI", key="dock_prompt", label_visibility="collapsed",
                         placeholder="Ask AI about alphas, datasets, failing gates…")
        sent = b.form_submit_button("Ask", icon=":material/auto_awesome:", width="stretch")
    if sent and q.strip():
        st.session_state["ai_pending"] = q.strip()
        st.session_state["page"] = "Ask AI"
        st.rerun()


def page_ai():
    s = ai.effective_settings()
    prov = ai.PROVIDERS[s["provider"]]
    theme.page_title("Ask AI", f"{prov.name} · {s['model'] or 'no model picked'}")
    has_key = ai.ready(s)
    if not has_key:
        st.info("Connect an AI provider first. Free options are listed in AI settings.")
        st.button("Open AI settings", icon=":material/tune:", on_click=go, args=("AI settings",), type="primary")
    c = st.columns([1.4, 1.4, 1, 1])
    c[0].toggle("Attach my latest results", key="ai_ctx_results")
    c[1].toggle("Attach my pool summary", key="ai_ctx_pool")
    if (st.session_state.get("ai_ctx_results") or st.session_state.get("ai_ctx_pool")) and prov.free:
        st.warning("You're on a provider with a free tier. " + ai.PRIVACY_NOTE, icon=":material/shield:")
    if c[3].button("New chat", icon=":material/refresh:", width="stretch"):
        st.session_state["ai_msgs"] = []
    pending = st.session_state.pop("ai_pending", None)
    if pending and has_key:
        with st.spinner("Thinking…"):
            ai_send(pending)
    msgs = st.session_state.setdefault("ai_msgs", [])
    if not msgs:
        st.markdown('<div class="af-muted">Try: <i>"Five low-turnover GLB ideas on analyst revisions, as JSONL"</i>, '
                    '<i>"Why would sub-universe fail on this alpha?"</i>, or <i>"Explain the IS ladder"</i>.</div>',
                    unsafe_allow_html=True)
    for i, m in enumerate(msgs):
        with st.chat_message(m["role"], avatar=":material/person:" if m["role"] == "user" else ":material/auto_awesome:"):
            st.markdown(m["content"])
            if m["role"] == "assistant":
                jl = ai.extract_jsonl(m["content"])
                if jl:
                    n = len(jl.splitlines())
                    if st.button(f"Review {n} alpha(s) in Import", key=f"ai_imp_{i}", icon=":material/playlist_add:"):
                        st.session_state["imp_text"] = jl
                        go("Import from Claude")
                        st.rerun()
    q = st.chat_input("Ask AI…", key="ai_prompt", disabled=not has_key)
    if q:
        st.session_state["ai_pending"] = q
        st.rerun()


def page_ai_settings():
    theme.page_title("AI settings", "One form for every provider. Keys stay in your computer's keychain.")
    cur = ai.get_settings()
    ids = list(ai.PROVIDERS)
    with st.container(border=True):
        pid = st.selectbox("Provider", ids, index=ids.index(cur["provider"]),
                           format_func=lambda k: ai.PROVIDERS[k].name, key="ai_set_provider")
        prov = ai.PROVIDERS[pid]
        st.caption(prov.note)
        base = prov.base_url
        if not prov.native:
            base = st.text_input("Base URL", value=cur["base_url"] if pid == cur["provider"] else prov.base_url,
                                 key=f"ai_set_base_{pid}", disabled=pid != "custom",
                                 help="Filled in by the preset. Only the Custom option lets you change it.")
        saved = ai.get_key(pid)
        k1, k2 = st.columns([3, 1], vertical_alignment="bottom")
        new_key = k1.text_input(("Optional LLM7 token" if pid == "free" else "API key") + f" ({ai.mask(saved)})",
                                type="password", key=f"ai_set_key_{pid}",
                                placeholder="Not needed: leave empty" if pid == "free" else
                                "Paste a new key to replace the saved one")
        if prov.key_url:
            k2.link_button("Get a key", prov.key_url, icon=":material/open_in_new:", width="stretch")
        key_for_list = new_key.strip() or saved
        models = st.session_state.get(f"ai_models_{pid}") or list(prov.suggested)
        m1, m2 = st.columns([3, 1], vertical_alignment="bottom")
        default_model = cur["model"] if pid == cur["provider"] else (prov.suggested[0] if prov.suggested else "")
        opts = sorted(set(models) | ({default_model} if default_model else set()))
        model = m1.selectbox("Model", opts + ["Other…"],
                             index=opts.index(default_model) if default_model in opts else 0, key=f"ai_set_model_{pid}")
        if model == "Other…":
            model = m1.text_input("Model ID", key=f"ai_set_model_other_{pid}")
        if m2.button("Load models", key=f"ai_load_{pid}", icon=":material/sync:", width="stretch",
                     disabled=not key_for_list and ai.needs_key(pid)):
            try:
                st.session_state[f"ai_models_{pid}"] = ai.list_models(pid, key_for_list, base)
                st.rerun()
            except ai.AIError as e:
                st.error(str(e))
        effort = cur["effort"]
        if prov.native:
            effort = st.select_slider("Effort", ["low", "medium", "high", "xhigh", "max"], value=cur["effort"],
                                      key="ai_set_effort", help="Higher effort thinks longer and costs more.")
        b1, b2, _ = st.columns([1, 1, 2])
        if b1.button("Save", type="primary", icon=":material/save:", width="stretch"):
            if new_key.strip() and not ai.set_key(pid, new_key):
                st.error("Couldn't store the key in the keychain.")
            ai.save_settings(pid, model or "", base if pid == "custom" else "", effort)
            st.success(f"Saved. Ask AI now uses {prov.name} · {model}.")
        if b2.button("Test", icon=":material/bolt:", width="stretch"):
            try:
                with st.spinner("Asking…"):
                    out = ai.chat([{"role": "user", "content": "Reply with the single word: ready"}],
                                  settings={"provider": pid, "model": model, "base_url": base, "effort": "low"},
                                  key=key_for_list)
                st.success(f"Connected: {out.strip()[:80]}")
            except ai.AIError as e:
                st.error(str(e))
        if saved and st.button("Remove saved key", key=f"ai_del_{pid}", icon=":material/delete:"):
            ai.set_key(pid, "")
            st.rerun()
    st.info("A claude.ai Pro subscription can't be plugged in here: Anthropic sells API access separately. "
            "Claude in your project (through Claude link) stays free to use.", icon=":material/info:")
    theme.section("API directory")
    st.warning(ai.PRIVACY_NOTE, icon=":material/shield:")
    for title, tiers in (("Free tiers: for trying things out (most also sell paid plans)", ("free", "free+paid")),
                         ("Paid only: for big batches and private research", ("paid",))):
        st.markdown(f"**{title}**")
        rows = [p for p in ai.PROVIDERS.values() if p.tier in tiers and p.key_url]
        for p in rows:
            a, b = st.columns([4, 1], vertical_alignment="center")
            a.markdown(f"**{p.name}** · <span class='af-muted'>{html_escape(p.note)}</span>", unsafe_allow_html=True)
            b.link_button("Open", p.key_url, width="stretch")
    st.caption("Limits and free models change often; each provider's page has the current terms.")



# ---------------------------------------------------------------------------
# SPC hub (v3.4): Systematic Prediction Challenge prompts
# ---------------------------------------------------------------------------
_SPC_FIELDS = {"spc_name": "", "spc_text": "", "spc_model": "Claude", "spc_ver": "", "spc_freq": "Weekly",
               "spc_weight": 0.5, "spc_out": "", "spc_id": ""}


def _spc_load(p: dict | None) -> None:
    """Callback: put a saved prompt (or a blank one) into the editor."""
    p = p or {}
    st.session_state.update({
        "spc_name": p.get("name", ""), "spc_text": p.get("text", ""),
        "spc_model": p.get("model", "Claude") if p.get("model") in spc.MODELS else "Claude",
        "spc_ver": p.get("model_version", ""),
        "spc_freq": p.get("frequency", "Weekly") if p.get("frequency") in spc.FREQUENCIES else "Weekly",
        "spc_weight": float(p.get("weight", 0.5) or 0), "spc_out": p.get("sample_output", ""), "spc_id": p.get("id", ""),
    })


def _spc_build() -> None:
    g = st.session_state
    g["spc_text"] = spc.build_prompt(g.get("spcb_name", ""), g.get("spcb_thesis", ""), g.get("spcb_why", ""),
                                     g.get("spcb_univ", ""), g.get("spcb_rules", ""), int(g.get("spcb_n", 50)),
                                     g.get("spcb_bal", "balanced"))
    if not g.get("spc_name"):
        g["spc_name"] = g.get("spcb_name", "")


def _spc_test() -> None:
    g = st.session_state
    try:
        out = ai.chat([{"role": "user", "content": g.get("spc_text", "")}], system=spc.SYSTEM_TEST, temperature=0)
        g["spc_out"] = out.strip()
        g["spc_test_msg"] = ("ok", "Test output added below. Check it before you use it as the Sample Output.")
    except ai.AIError as e:
        g["spc_test_msg"] = ("err", str(e))


def _spc_report(text: str, key: str) -> dict:
    rep = spc.validate_output(text)
    if not (text or "").strip():
        return rep
    s = rep["stats"]
    if rep["ok"]:
        st.success(f"Valid: {s.get('stocks', 0)} stocks, {s.get('longs', 0)} long / {s.get('shorts', 0)} short. "
                   "Structure only: a valid ISIN can still belong to a different company, so spot-check a few.",
                   icon=":material/check_circle:")
    else:
        st.error(f"{len(rep['errors'])} problem(s) would fail validation.", icon=":material/error:")
    if s:
        k = st.columns(5)
        k[0].metric("Stocks", s["stocks"])
        k[1].metric("Long / short", f"{s['longs']} / {s['shorts']}")
        k[2].metric("Net / gross", f"{s['net']} / {s['gross']}")
        k[3].metric("Avg horizon", f"{s['avg_horizon']} d" if s["avg_horizon"] is not None else "-")
        k[4].metric("Output tokens (est.)", f"{s['output_tokens_est']:,}")
    if rep["errors"]:
        with st.expander(f"Errors ({len(rep['errors'])})", expanded=True):
            st.markdown("\n".join(f"- {html_escape(e)}" for e in rep["errors"][:80]))
    if rep["warnings"]:
        with st.expander(f"Advice ({len(rep['warnings'])})", expanded=not rep["errors"]):
            st.markdown("\n".join(f"- {html_escape(w)}" for w in rep["warnings"][:80]))
    if rep["rows"]:
        st.dataframe(pd.DataFrame(rep["rows"]), hide_index=True, width="stretch", height=280, key=f"{key}_tbl",
                     column_config={"confidence_score": st.column_config.NumberColumn(format="%.2f"),
                                    "return_prediction": st.column_config.NumberColumn(format="%.3f")})
    return rep


def page_spc():
    theme.page_title("SPC hub", "Write, test and track Systematic Prediction Challenge prompts. You submit them on "
                                "BRAIN yourself.")
    for k, v in _SPC_FIELDS.items():
        st.session_state.setdefault(k, v)
    prompts = spc.load_prompts()
    lim = spc.limits(prompts)
    k = st.columns(4)
    k[0].metric("Active prompts", f"{lim['active']} / {spc.MAX_ACTIVE}", help="Submitted with weight above 0.")
    k[1].metric("Submitted today", f"{lim['today']} / {spc.MAX_PER_DAY}")
    k[2].metric("Distinct stocks covered", f"{lim['distinct']} / {spc.TARGET_DISTINCT}",
                help="Across the sample outputs of your submitted prompts. BRAIN asks for about 300 different stocks "
                     "overall, with little overlap between prompts.")
    k[3].metric("Saved prompts", len(prompts))

    t_write, t_check, t_mine, t_how = st.tabs(["Write a prompt", "Check an output", "My prompts", "How SPC works"])

    with t_write:
        with st.expander("Guided builder: answer five questions, get a complete prompt", expanded=not st.session_state["spc_text"]):
            c = st.columns([1.2, 1, 1])
            c[0].text_input("Thesis name", key="spcb_name", placeholder="e.g. FCF quality screen")
            c[1].number_input("How many stocks", 10, 100, 50, 5, key="spcb_n")
            c[2].selectbox("Long / short mix", ["balanced", "long", "short", "free"], key="spcb_bal",
                           format_func={"balanced": "Half long, half short", "long": "Mostly long",
                                        "short": "Mostly short", "free": "Let the thesis decide"}.get)
            st.text_area("1 · The effect you expect", key="spcb_thesis", height=70,
                         placeholder="e.g. Companies with rising free-cash-flow margins and upward estimate revisions "
                                     "keep outperforming for weeks after results.")
            st.text_area("2 · Why the market misprices it", key="spcb_why", height=70,
                         placeholder="e.g. Analysts anchor on last quarter and revise slowly; investors underreact to "
                                     "cash-flow quality because headlines focus on EPS.")
            st.text_area("3 · Where to look", key="spcb_univ", height=60,
                         placeholder="e.g. Large and mid caps in US, Europe and Japan; skip banks and REITs.")
            st.text_area("4 · How to score each stock", key="spcb_rules", height=90,
                         placeholder="e.g. Long: FCF margin up 2 quarters, revisions up, valuation below sector median. "
                                     "Short: FCF falling while EPS beats (accrual-driven), revisions down.")
            st.button("Build the prompt", type="primary", icon=":material/construction:", on_click=_spc_build,
                      key="spcb_go")
            st.caption("The builder adds the exact output format, the ISIN/MIC rules, horizon and return definitions, "
                       "and the lowest-temperature line for you.")

        theme.section("The seven submission fields")
        c = st.columns([2, 1.1, 1.1, 1.1, 0.9])
        c[0].text_input("1 · Prompt Name", key="spc_name", placeholder="e.g. FCF Quality Screen")
        c[1].selectbox("3 · Model", spc.MODELS, key="spc_model")
        c[2].text_input("4 · Model Version", key="spc_ver", max_chars=spc.MAX_VERSION_CHARS,
                        placeholder="optional, e.g. opus4.8")
        c[3].selectbox("5 · Update Frequency", spc.FREQUENCIES, key="spc_freq")
        c[4].number_input("6 · Weight", 0.0, 1.0, step=0.05, format="%.2f", key="spc_weight",
                          help="Your conviction, 0 to 1. 0 = it doesn't run. Weight changes apply from the next cycle.")
        text = st.text_area("2 · Prompt Text", key="spc_text", height=340, max_chars=spc.MAX_PROMPT_CHARS)
        st.caption(f"{len(text):,} / {spc.MAX_PROMPT_CHARS:,} characters · about {spc.estimate_tokens(text):,} "
                   "tokens. The text can't be edited after you submit it, only the weight.")
        checks = spc.prompt_checks(text)
        n_ok = sum(c["ok"] for c in checks)
        with st.expander(f"Prompt checklist: {n_ok} of {len(checks)}", expanded=bool(text) and n_ok < len(checks)):
            for item in checks:
                st.markdown(f"{'✅' if item['ok'] else '⚪'} **{html_escape(item['label'])}**  \n"
                            f"<span class='af-muted'>{html_escape(item['tip'])}</span>", unsafe_allow_html=True)
            st.caption("Keyword checks to catch gaps, not a score. BRAIN judges prompts on their PnL.")

        theme.section("7 · Sample Output")
        c = st.columns([1.3, 3])
        prov = ai.PROVIDERS[ai.effective_settings()["provider"]].name
        c[0].button(f"Test with AI ({prov})", icon=":material/science:", on_click=_spc_test, key="spc_test",
                    disabled=not text.strip(), width="stretch")
        c[1].caption("Runs your prompt once with the provider in AI settings, at the lowest temperature where it "
                     "allows one. Most API models can't search the web here, so prices and catalysts may be stale. "
                     "Test on the model you'll name in field 3 before you paste the final output.")
        msg = st.session_state.pop("spc_test_msg", None)
        if msg:
            (st.success if msg[0] == "ok" else st.error)(msg[1])
        out = st.text_area("Paste the JSON your model produced", key="spc_out", height=200,
                           placeholder='[{"company_name": "Apple Inc.", "ticker": "AAPL", "isin": "US0378331005", ...}]')
        rep = _spc_report(out, "spcw")
        shared = spc.shared_with_others(out, prompts, st.session_state.get("spc_id") or None)
        if shared:
            st.warning("Overlap with your saved prompts: " + ", ".join(f"{n} ({k} stocks)" for n, k in shared[:6])
                       + ". BRAIN wants prompts to target different stocks.", icon=":material/join_inner:")

        c = st.columns([1, 1, 3])
        if c[0].button("Save prompt", type="primary", icon=":material/save:", key="spc_save",
                       disabled=not (st.session_state["spc_name"].strip() and text.strip()), width="stretch"):
            g = st.session_state
            saved = spc.save_prompt({**next((p for p in prompts if p.get("id") == g["spc_id"]), {}),
                                     "id": g["spc_id"] or None, "name": g["spc_name"].strip(), "text": text,
                                     "model": g["spc_model"], "model_version": g["spc_ver"].strip(),
                                     "frequency": g["spc_freq"], "weight": g["spc_weight"], "sample_output": out,
                                     "valid": bool(rep.get("ok"))})
            g["spc_id"] = saved["id"]
            st.toast(f"Saved “{saved['name']}”.")
            st.rerun()
        c[1].button("New prompt", icon=":material/add:", on_click=_spc_load, args=(None,), key="spc_new",
                    width="stretch")

        with st.expander("Copy into BRAIN (field by field)"):
            cur = {"name": st.session_state["spc_name"], "text": text, "model": st.session_state["spc_model"],
                   "model_version": st.session_state["spc_ver"], "frequency": st.session_state["spc_freq"],
                   "weight": st.session_state["spc_weight"], "sample_output": out}
            for label, val in spc.copy_fields(cur):
                st.caption(label)
                st.code(val or "-", language="json" if label.startswith("7") else None, wrap_lines=True)
            st.caption("Use the copy icon at the top right of each box. After you submit on BRAIN, mark the prompt "
                       "as submitted under My prompts so the limits above stay right.")

    with t_check:
        st.caption("Paste any SPC output to check it against the published format: valid JSON, all seven keys, "
                   "ISIN check digit, 4-letter MIC, confidence from -1 to 1, horizon a whole number under 60, "
                   "positive return.")
        txt = st.text_area("JSON output", key="spc_check_txt", height=260)
        _spc_report(txt, "spcc")

    with t_mine:
        if not prompts:
            st.info("No saved prompts yet. Write one on the first tab and press Save prompt.")
        else:
            rows = []
            for p in sorted(prompts, key=lambda x: x.get("updated", ""), reverse=True):
                v = spc.validate_output(p.get("sample_output", "")) if p.get("sample_output") else {"ok": False, "stats": {}}
                rows.append({"name": p.get("name"), "model": p.get("model"), "frequency": p.get("frequency"),
                             "weight": p.get("weight"), "stocks": (v.get("stats") or {}).get("stocks"),
                             "output": "valid" if v.get("ok") else ("missing" if not p.get("sample_output") else "fix"),
                             "status": p.get("status", "draft"), "submitted": p.get("submitted_on", ""),
                             "updated": p.get("updated", ""), "_id": p.get("id")})
            df = pd.DataFrame(rows)
            st.dataframe(df.drop(columns=["_id"]), hide_index=True, width="stretch",
                         column_config={"weight": st.column_config.NumberColumn(format="%.2f")})
            by_name = {f"{r['name']}  ·  {r['status']}  ·  {r['_id']}": r["_id"] for r in rows}
            pick = st.selectbox("Prompt", list(by_name), key="spc_pick")
            pid = by_name.get(pick)
            p = next((x for x in prompts if x.get("id") == pid), None)
            c = st.columns(4)
            c[0].button("Open in editor", icon=":material/edit:", on_click=_spc_load, args=(p,), key="spc_open",
                        width="stretch")
            if c[1].button("Mark submitted today", icon=":material/task_alt:", key="spc_mark", width="stretch",
                           disabled=not p or p.get("status") == "submitted"):
                spc.mark_submitted(pid)
                st.rerun()
            neww = c[2].number_input("Weight", 0.0, 1.0, float((p or {}).get("weight") or 0), 0.05, format="%.2f",
                                     key=f"spc_w_{pid}", label_visibility="collapsed")
            if c[2].button("Set weight", key="spc_setw", width="stretch", disabled=not p):
                spc.save_prompt({**p, "weight": neww})
                st.rerun()
            if c[3].button("Delete", icon=":material/delete:", key="spc_del", width="stretch", disabled=not p):
                spc.delete_prompt(pid)
                st.rerun()

            theme.section("Overlap between prompts")
            names, matrix, distinct = spc.overlap(sorted(prompts, key=lambda x: x.get("name", "")))
            if len(names) >= 2 and any(any(r) for r in matrix):
                st.dataframe(pd.DataFrame(matrix, index=names, columns=names), width="stretch")
                st.caption(f"Shared stocks between each pair (the diagonal is each prompt's own count). "
                           f"{distinct} distinct stocks across all saved prompts; aim for about "
                           f"{spc.TARGET_DISTINCT} with little overlap.")
            else:
                st.caption("Save two or more prompts with sample outputs to see their overlap.")

    with t_how:
        st.markdown(
            "**What it is.** A monthly challenge: you write a text thesis, an LLM turns it into a list of global "
            "stocks with long/short weights, and BRAIN tracks the PnL. The top 50 consultants by cumulative monthly "
            "PnL share split a USD 10,000 pool (USD 200 each).\n\n"
            "**Step by step**\n"
            "1. Pick one market inefficiency you can explain: who gets it wrong, and why the gap closes.\n"
            "2. Build the prompt with the guided builder, or paste your own, and clear the checklist.\n"
            "3. Run it on the exact model you'll name (Claude, GPT, Gemini, DeepSeek, Kimi, Qwen3, GLM, Llama, "
            "Minimax or Mistral) several times. Keep it inside 32,000 tokens.\n"
            "4. Paste the output into Sample Output and fix every error. ISIN and MIC must be structurally correct.\n"
            "5. Check overlap with your other prompts. Different prompts should target different stocks.\n"
            "6. Copy the seven fields into BRAIN's SPC submission form, then mark the prompt submitted here.\n"
            "7. Adjust weights later as results come in. Prompt text can't be edited after submission.\n\n"
            "**Limits:** 50 active prompts (weight above 0) and 50 submissions a day. About 50 stocks per prompt, "
            "about 300 different stocks across all prompts.\n\n"
            "**What makes a strong prompt**\n"
            "- Specific: one focused effect beats a broad request for good stocks.\n"
            "- A real inefficiency with economic logic, not a pile of filters.\n"
            "- Different from plain momentum, reversal, value and volatility.\n"
            "- Built-in skepticism: keep only clear cases, skip borderline names.\n"
            "- Robust: the idea should make sense outside one historical period.\n"
            "- Different mechanisms across your prompts, not small variations of one.\n"
            "- Horizons tied to real catalysts (earnings dates, events), never one default number.")



# ---------------------------------------------------------------------------
# BRAIN feed (v3.4): announcements, competitions, theme datasets, pyramid multipliers
# ---------------------------------------------------------------------------
def refresh_feed() -> tuple[bool, str]:
    try:
        f = feed.fetch(client())
    except Exception as e:  # noqa: BLE001
        return False, f"Couldn't read from BRAIN: {e}"
    feed.save(f)
    note = ""
    repo = gh_repo()
    if repo:
        try:
            repo.put_file("outbox/brain/feed.md", feed.to_markdown(f), "brain feed")
            repo.put_file("outbox/brain/feed.json", json.dumps(f, indent=1, default=str)[:900_000], "brain feed json")
            note = " A copy went to the Claude link."
        except Exception as e:  # noqa: BLE001
            note = f" (Couldn't send the copy to the Claude link: {e})"
    return True, f"Read {len(f['messages'])} announcements, {len(f['competitions'])} competitions, " \
                 f"{len(f['theme_datasets'])} theme datasets.{note}"


def page_feed():
    theme.page_title("BRAIN feed", "Announcements, competitions, theme datasets and pyramid multipliers from your "
                                   "BRAIN account, in one place.")
    f = feed.load()
    c = st.columns([1.2, 3])
    if c[0].button("Refresh from BRAIN", type="primary", icon=":material/refresh:", key="feed_go",
                   disabled=not auth_info(), width="stretch"):
        with st.spinner("Reading your BRAIN account…"):
            ok, msg = refresh_feed()
        (st.success if ok else st.error)(msg)
        f = feed.load()
    c[1].caption(("Last read " + f["fetched"] + ". " if f.get("fetched") else "Not read yet. ")
                 + ("" if auth_info() else "Sign in on Connect first. ")
                 + "Read-only: nothing is changed on your account.")
    if not f:
        return
    for k, v in (f.get("errors") or {}).items():
        st.warning(f"{k}: {v}")

    pp = f.get("pp_theme") or {}
    theme.section("Power Pool theme")
    if pp.get("theme"):
        st.markdown(f"<div class='af-hero-mini'><b style='font-size:1.25rem'>{html_escape(pp['theme'])}</b><br>"
                    f"<span class='af-muted'>From “{html_escape(pp.get('title', ''))}” "
                    f"({html_escape(pp.get('date', '')[:10])}). The PowerPool page fills this in for you.</span></div>",
                    unsafe_allow_html=True)
    else:
        st.info("No theme found in the announcements. "
                + (f"Newest Power Pool announcement: “{pp['title']}”. Read it below and type the theme on the "
                   "PowerPool page." if pp.get("title") else "Check the Power Pool page on BRAIN."))

    if f.get("competitions"):
        theme.section("Your competitions")
        st.dataframe(pd.DataFrame(f["competitions"]), hide_index=True, width="stretch")
    if f.get("theme_datasets"):
        theme.section("Theme datasets")
        st.dataframe(pd.DataFrame(f["theme_datasets"]), hide_index=True, width="stretch", height=300,
                     column_config={"coverage": st.column_config.NumberColumn(format="%.2f")})
        st.caption("Datasets BRAIN lists under an active theme for each region (default universe, delay 1).")
    if f.get("multipliers"):
        theme.section("Pyramid multipliers")
        st.dataframe(pd.DataFrame(f["multipliers"]), hide_index=True, width="stretch", height=260)
        st.caption("Higher multipliers pay more for alphas in that region and data category.")
    theme.section("Announcements")
    q = st.text_input("Search announcements", key="feed_q", placeholder="e.g. power pool, competition, dataset")
    shown = [m for m in f.get("messages", []) if not q or q.lower() in (m["title"] + m["text"]).lower()]
    for m in shown[:40]:
        with st.expander(f"{m['date'][:10]}  ·  {m['title']}"):
            st.text(m["text"][:6000] or "(no text)")
    if not shown:
        st.caption("Nothing matches.")



# ---------------------------------------------------------------------------
# v3.5: Guide, Setup, Share
# ---------------------------------------------------------------------------
def page_guide():
    theme.page_title("Guide", "Everything you need to use the app, from first start to submission.")
    q = st.text_input("Search the guide", key="guide_q", placeholder="e.g. face check, turnover, PowerPool, phone")
    hits = [(t, b) for t, b in guide.GUIDE if not q or q.lower() in (t + b).lower()]
    page_hits = [(k, v) for k, v in HELP.items() if q and q.lower() in (k + v).lower()]
    for i, (title, body) in enumerate(hits):
        with st.expander(title, expanded=bool(q) or i == 0):
            st.markdown(body)
    if q:
        for k, v in page_hits:
            with st.expander(f"Page notes · {k}"):
                st.markdown(v)
        if not hits and not page_hits:
            st.info("Nothing matches. Try a shorter word.")
    else:
        theme.section("Page by page")
        pick = st.selectbox("Notes for one page", list(HELP), key="guide_page")
        st.markdown(HELP[pick])


def setup_steps() -> list[dict]:
    s = ai.get_settings()
    steps = [
        {"key": "brain", "label": "Sign in to BRAIN", "done": bool(auth_info()), "page": "Connect", "required": True,
         "how": "Your own BRAIN email and password; do the face check if asked."},
        {"key": "ai", "label": "Connect an AI (optional)", "done": ai.ready(ai.effective_settings()),
         "page": "AI settings", "required": False,
         "how": "Pick a provider, paste a key, load models. Free tiers are listed there."},
        {"key": "theme", "label": "Pick a colour theme (optional)", "done": store.kv_get("theme") is not None,
         "page": "Appearance", "required": False, "how": "Ten themes and a custom accent."},
        {"key": "desktop", "label": "Desktop app icon", "done": bool(desktop.status().get("paths")),
         "page": "Setup", "required": False,
         "how": "An 'Alpha Factory' icon on your desktop that opens the app in its own window. Made automatically on "
                "Windows; the button below remakes it."},
        {"key": "phone", "label": "Phone app (optional)",
         "done": bool((store.kv_get("phone") or {}).get("on") or (store.kv_get("phone") or {}).get("serve")),
         "page": "Phone", "required": False, "how": "Install the app on your phone's home screen, behind a PIN."},
        {"key": "server", "label": "Cloud server 24/7 (optional)", "done": keystore.server_mode(),
         "page": "Cloud server", "required": False,
         "how": "Keep sims running with the laptop off; the phone app then works on its own."},
        {"key": "link", "label": "Claude link (advanced, optional)", "done": load_token() is not None,
         "page": "Claude link", "required": False,
         "how": "Only if you work with Claude in a project: a private GitHub repo carries batches and results."},
    ]
    return steps


def page_setup():
    theme.page_title("Setup", "A few short steps. Only the first one is required.")
    steps = setup_steps()
    done = sum(s["done"] for s in steps)
    st.progress(done / len(steps), text=f"{done} of {len(steps)} done")
    for i, s in enumerate(steps, 1):
        with st.container(border=True):
            c = st.columns([0.35, 3.2, 1.1])
            c[0].markdown(f"### {'✅' if s['done'] else i}")
            c[1].markdown(f"**{s['label']}**  \n<span class='af-muted'>{html_escape(s['how'])}</span>",
                          unsafe_allow_html=True)
            c[2].button("Done ✓" if s["done"] else "Open", key=f"setup_{s['key']}", on_click=go, args=(s["page"],),
                        width="stretch", type="secondary" if s["done"] else "primary")
    if steps[0]["done"]:
        st.success("You're ready. Start on Home, or read the Guide for a tour.", icon=":material/check_circle:")
    if st.button("Hide the setup reminder on Home", key="setup_hide"):
        store.kv_set("setup_dismissed", True)
        st.toast("Hidden. Setup stays in the menu under System.")

    theme.section("Desktop app")
    if desktop.supported():
        ds = desktop.status()
        if ds.get("paths"):
            st.caption("Icon: " + " · ".join(ds["paths"]))
        if st.button("Make the desktop icon again" if ds.get("paths") else "Make the desktop icon", key="mk_icon",
                     icon=":material/desktop_windows:"):
            try:
                made = desktop.create_shortcuts()
                st.success("Done: double-click **Alpha Factory** on your desktop next time. It opens in its own "
                           "window, and starts the engine if it isn't running.")
                st.caption(" · ".join(made))
            except Exception as e:  # noqa: BLE001
                st.error(f"Couldn't make the icon: {e}")
    else:
        st.caption("Desktop icons are made on Windows. On Mac/Linux start the app with start.sh.")

    update_panel()


def setup_banner() -> None:
    if store.kv_get("setup_dismissed") or auth_info():
        return
    with st.container(border=True):
        c = st.columns([4, 1])
        c[0].markdown("**Welcome.** Sign in to BRAIN to start. Setup takes about two minutes and only the first step "
                      "is required.")
        c[1].button("Open setup", type="primary", on_click=go, args=("Setup",), key="setup_banner", width="stretch")


def page_share():
    theme.page_title("Share", "Send results to other consultants as a clean report. Your code stays private unless "
                              "you include it.")
    batches = store.list_batches()
    c = st.columns([2, 1.2, 1.2])
    b = c[0].selectbox("What to share", ["(passing alphas, last 30 days)"] + batches, key="sh_batch")
    only_pass = c[1].checkbox("Only passing alphas", True, key="sh_pass")
    include_code = c[2].checkbox("Include code", False, key="sh_code",
                                 help="Expressions are your edge, and BRAIN's terms may limit sharing them. Off by "
                                      "default.")
    if b.startswith("("):
        rows = [r for r in store.list_alphas(["DONE"], limit=5000)
                if (r.get("updated_at") or 0) >= time.time() - 30 * 86400]
    else:
        rows = store.list_alphas(["DONE", "ERROR"], batch=b, limit=5000)
    if only_pass:
        rows = [r for r in rows if overall(r).startswith("PASS")]
    rows = sorted(rows, key=lambda r: -((r.get("metrics") or {}).get("sharpe") or -99))
    if not rows:
        st.info("Nothing to share with these filters.")
        return
    c = st.columns([2, 1.4])
    title = c[0].text_input("Title", value=f"Research results · {b if not b.startswith('(') else 'last 30 days'}",
                            key="sh_title")
    author = c[1].text_input("Your name (optional)", key="sh_author")
    note = st.text_area("Note for readers (optional)", key="sh_note", height=70,
                        placeholder="e.g. GLB analyst-revision ideas, MINVOL1M, Max Trade ON")
    if include_code:
        st.warning("The report will contain your alpha expressions. Share it only with people you'd give them to.",
                   icon=":material/lock_open:")
    s = share.summary(rows)
    k = st.columns(4)
    k[0].metric("Alphas", s["alphas"])
    k[1].metric("Simulated", s["simulated"])
    k[2].metric("Pass every gate", s["passing"])
    k[3].metric("Median Sharpe", f"{s['median_sharpe']:.2f}" if s["median_sharpe"] is not None else "-")
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M")
    d = st.columns(4)
    d[0].download_button("HTML report", share.to_html(rows, title, author, note, include_code),
                         file_name=f"alpha_report_{stamp}.html", mime="text/html", type="primary",
                         icon=":material/description:", width="stretch",
                         help="Opens in any browser, phone included. Looks like this app.")
    d[1].download_button("Markdown", share.to_markdown(rows, title, include_code), file_name=f"alpha_report_{stamp}.md",
                         icon=":material/notes:", width="stretch", help="For chats, Notion, GitHub.")
    d[2].download_button("CSV", to_csv(rows) if include_code else _csv_no_code(rows),
                         file_name=f"alpha_results_{stamp}.csv", mime="text/csv", icon=":material/table:",
                         width="stretch")
    d[3].download_button("Importable (JSONL)", share.to_jsonl(rows), file_name=f"alphas_{stamp}.jsonl",
                         icon=":material/upload_file:", width="stretch", disabled=not include_code,
                         help="For another copy of this app (Import page). Contains code, so tick Include code first.")
    with st.expander("Preview"):
        st.html(share.to_html(rows[:25], title, author, note, include_code))


def _csv_no_code(rows: list[dict]) -> str:
    return to_csv([{**r, "expression": "", "selection": ""} for r in rows])



def pin_gate() -> None:
    """Visitors that aren't this computer must enter the PIN (phone access)."""
    ip = getattr(st.context, "ip_address", None)
    try:
        headers = dict(st.context.headers)
    except Exception:  # noqa: BLE001
        headers = {}
    if phone.is_local_visitor(ip, headers) or st.session_state.get("pin_ok"):
        return
    st.markdown(f"<div style='max-width:420px;margin:12vh auto 0'>{theme.brand()}</div>", unsafe_allow_html=True)
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        ps = phone.settings()
        if not phone.has_pin() or not (ps.get("on") or ps.get("serve")):
            st.error("Phone access is off on this computer. Turn it on under System → Phone access.")
            st.stop()
        tries = st.session_state.get("pin_tries", 0)
        if tries >= phone.MAX_TRIES:
            st.error("Too many wrong PINs. Close this tab and try again later.")
            st.stop()
        with st.form("pin_form"):
            pin = st.text_input("PIN", type="password", max_chars=12, placeholder="6 to 12 digits")
            ok = st.form_submit_button("Unlock", type="primary", width="stretch")
        if ok:
            if phone.check_pin(pin):
                st.session_state["pin_ok"] = True
                st.rerun()
            st.session_state["pin_tries"] = tries + 1
            time.sleep(1.5)
            st.error(f"Wrong PIN ({phone.MAX_TRIES - tries - 1} tries left).")
    st.stop()


def page_phone():
    theme.page_title("Phone app", "Put Alpha Factory on your phone's home screen. The laptop does the work; the phone "
                                  "is its screen, so keep the laptop on.")
    s = phone.settings()
    ts_cli = phone.tailscale_cli()
    ts_url = phone.tailscale_url() if ts_cli else None
    serving = bool(s.get("serve")) and ts_cli is not None
    k = st.columns(3)
    k[0].metric("PIN", "Set" if phone.has_pin() else "Not set")
    k[1].metric("Tailscale", "Signed in" if ts_url else ("Installed" if ts_cli else "Not installed"))
    k[2].metric("Phone app link", "On" if serving else "Off")

    theme.section("1 · Choose a PIN")
    c = st.columns([1.4, 1.4, 1])
    p1 = c[0].text_input("New PIN", type="password", max_chars=12, key="ph_p1", placeholder="6 to 12 digits")
    p2 = c[1].text_input("Repeat it", type="password", max_chars=12, key="ph_p2")
    if c[2].button("Save PIN", type="primary", key="ph_save", width="stretch", disabled=not p1):
        if p1 != p2:
            st.error("The two PINs don't match.")
        else:
            try:
                phone.set_pin(p1)
                st.success("PIN saved (stored as a salted hash, never in plain text).")
            except ValueError as e:
                st.error(str(e))

    theme.section("2 · Connect laptop and phone with Tailscale (free, one time)")
    st.markdown(
        "Tailscale is a free private network between your own devices. The phone app works from anywhere "
        "(bus, office), over an encrypted link that only your devices can open.\n\n"
        "1. Install Tailscale on this laptop: [tailscale.com/download](https://tailscale.com/download) and sign in.\n"
        "2. Install the **Tailscale** app on your phone (Play Store / App Store) and sign in with the **same** "
        "account.")
    if not ts_cli:
        st.info("Tailscale isn't installed on this laptop yet. Install it, then reopen this page.",
                icon=":material/download:")
    elif not ts_url:
        st.warning("Tailscale is installed but not signed in or not running. Open Tailscale from the taskbar and "
                   "sign in.", icon=":material/login:")

    theme.section("3 · Turn on the phone app link")
    b = st.columns([1.3, 1.3, 2])
    if b[0].button("Turn on", type="primary", key="ts_on", icon=":material/lock:",
                   disabled=not (ts_url and phone.has_pin()), width="stretch",
                   help="Needs a PIN and Tailscale signed in."):
        try:
            out = phone.serve_on()
            s["serve"] = True
            store.kv_set(phone.KV_KEY, s)
            st.success("Phone app link is on.")
            if "https://login.tailscale.com" in out:
                st.warning("Tailscale asks you to switch on HTTPS once. Open the link below, press Enable, then "
                           "press Turn on again.")
            if out:
                st.code(out, language=None)
        except Exception as e:  # noqa: BLE001
            st.error(f"Couldn't start the link: {e}")
    if b[1].button("Turn off", key="ts_off", disabled=not serving, width="stretch", icon=":material/lock_open:"):
        try:
            phone.serve_off()
        except Exception as e:  # noqa: BLE001
            st.error(str(e))
        s["serve"] = False
        store.kv_set(phone.KV_KEY, s)
        st.rerun()

    theme.section("4 · Install it on your phone")
    if serving and ts_url:
        st.markdown("Open this address on your phone:")
        st.code(ts_url, language=None)
    st.markdown(
        "- **Android (Chrome):** open the address, enter your PIN, then **⋮ → Install app** (or *Add to Home "
        "screen*). You get an **Alpha Factory** icon that opens full screen like any app.\n"
        "- **iPhone (Safari):** open the address, enter your PIN, then **Share → Add to Home Screen**.\n"
        "- The PIN is asked each time the app opens on the phone. Submitting still needs the typed alpha ID.\n"
        "- Keep the laptop on and awake (Windows Settings → Power → Sleep: Never while plugged in).")

    with st.expander("No Tailscale? Same Wi-Fi only (older way)"):
        addr = phone.listening_address()
        live = addr == "0.0.0.0"
        want = bool(s.get("on"))
        on = st.toggle("Allow phones on my Wi-Fi to open this app", want, key="ph_on", disabled=not phone.has_pin(),
                       help="Set a PIN first.")
        if on != want:
            phone.set_enabled(on)
            st.rerun()
        if want != live:
            st.warning("Restart the app to apply this. Running sims carry on after the restart.",
                       icon=":material/restart_alt:")
            if st.button("Restart now", type="primary", key="ph_restart", icon=":material/restart_alt:"):
                st.info("Restarting. This page reconnects by itself in a few seconds.")
                time.sleep(1)
                phone.restart()
        if live:
            for a in phone.addresses():
                st.markdown(f"**{a['kind']}**")
                st.code(a["url"], language=None)
        st.caption("This link isn't encrypted and only works at home on the same Wi-Fi, and phones can only add it "
                   "as a shortcut, not install it. Use it on your own network, never public Wi-Fi. The first time, "
                   "Windows may ask whether Python can use the network: allow Private networks only.")

def _submitted_ids() -> set[str]:
    ids = {x["id"] for x in store.get_library() if x.get("id")}
    ids |= {r["alpha_id"] for r in store.list_alphas(["DONE"], limit=20000) if r.get("submitted") and r.get("alpha_id")}
    return ids


def passed_refresh(n: int) -> str:
    """Refresh: run BRAIN's submission check on the top-n sim passers that haven't been checked, and fill in
    pyramid names for ready alphas that don't have them yet. No simulations are used."""
    from factory import passed
    sub = _submitted_ids()
    rows = store.list_alphas(["DONE"], limit=20000)
    todo = passed.needs_check(rows, sub)[:n]
    bar = st.progress(0.0, text="Starting…")
    done = 0
    for j, r in enumerate(todo, 1):
        bar.progress((j - 1) / max(1, len(todo)), text=f"BRAIN check {j}/{len(todo)}: {r.get('tag') or r['alpha_id']}…")
        res = client().check(r["alpha_id"], max_wait=300)
        if not res.get("_error"):
            store.update_alpha(r["id"], checks=(res.get("is") or {}).get("checks") or [])
            done += 1
    filled = 0
    for a in passed.ready(store.list_alphas(["DONE"], limit=20000), sub):
        if a.get("pyramids") is None:
            try:
                al = client().get_alpha(a["alpha_id"])
                row = store.get_alpha(int(a["id"]))
                m = dict(row.get("metrics") or {})
                m["pyramids"] = passed.pyramids_from_alpha(al)
                store.update_alpha(int(a["id"]), metrics=m)
                filled += 1
            except Exception:  # noqa: BLE001
                pass
    bar.progress(1.0, text="Done.")
    store.kv_set("passed_refreshed", time.time())
    return f"Checked {done} of {len(todo)} new sim passers; filled pyramids for {filled}."


def page_passed():
    if st.session_state.get("tip_ready_n"):
        maybe_tip_nudge(f"🎉 {st.session_state['tip_ready_n']} alpha(s) ready to submit. Kazi safi!")
    from factory import passed
    theme.page_title("Ready to submit", "Every finished alpha that passes all of BRAIN's submission checks and isn't "
                                        "submitted yet, in a suggested order. You submit by hand.")
    sub = _submitted_ids()
    rows_all = store.list_alphas(["DONE"], limit=20000)
    waiting = passed.needs_check(rows_all, sub)
    c = st.columns([1.1, 1.3, 3])
    n = c[1].number_input("Check up to", 1, 30, min(10, max(1, len(waiting))), key="pa_n",
                          help="BRAIN's check takes up to a few minutes each and is rate-limited per hour.")
    if c[0].button("🔄 Refresh", type="primary", width="stretch", disabled=not auth_info(),
                   help="Runs BRAIN's submission check on new sim passers (no sims used), then reloads the list."):
        st.session_state["pa_msg"] = passed_refresh(int(n))
        st.rerun()
    last = store.kv_get("passed_refreshed", 0) or 0
    c[2].caption((f"Last refresh {dt.datetime.fromtimestamp(last).strftime('%H:%M')}. " if last else "") +
                 f"**{len(waiting)}** finished alphas pass the sim gates but haven't had BRAIN's correlation check yet: "
                 "Refresh checks them. The list below also updates by itself every minute.")
    if st.session_state.get("pa_msg"):
        st.success(st.session_state.pop("pa_msg"))
    if not auth_info():
        st.info("Sign in on Connect to run checks.")

    @st.fragment(run_every="60s")
    def _table():
        rows = store.list_alphas(["DONE"], limit=20000)
        items = passed.ready(rows, _submitted_ids())
        if items:
            st.session_state["tip_ready_n"] = len(items)
        if not items:
            st.info("Nothing ready yet. Press Refresh to check new sim passers, or see Near passers for alphas one "
                    "fix away.", icon=":material/hourglass_empty:")
            return
        ids = [a["alpha_id"] for a in items]
        corr = analysis.pnl_correlation(ids) if len(ids) > 1 else None
        groups = nearpass.sibling_groups(items, corr)
        best = nearpass.pick_best(items, groups)
        items = passed.plan(items, groups, best)
        today = dt.datetime.now().replace(hour=0, minute=0, second=0).timestamp()
        k = st.columns(4)
        k[0].metric("Ready", len(items))
        k[1].metric("Submit-first picks (★)", len(best))
        k[2].metric("Days needed", max([a["day"] for a in items if a.get("day")] or [0]),
                    help="At BRAIN's limit of 4 regular alphas + 1 SuperAlpha a day.")
        k[3].metric("Submitted today (via the app)", len(store.submissions_since(today)))
        st.caption("★ = submit first in its sibling group (local PnL corr ≥ 0.7). The others in a group will most "
                   "likely fail self-correlation once the ★ is in. **Genius 0** = touches 3+ pyramids, so it earns no "
                   "pyramid credit. Submit on BRAIN or on the Submit page; nothing is submitted for you.")
        df = pd.DataFrame([{
            "day": a.get("day") or "", "": "★" if a["alpha_id"] in best else "", "group": f"G{groups.get(a['alpha_id'])}",
            "alpha": a["alpha_id"], "type": a.get("kind"), "region": a.get("region"), "Sharpe": a.get("sharpe"),
            "Fitness": a.get("fitness"), "2Y": a.get("two_year"), "prod corr": a.get("prod"), "self corr": a.get("self_corr"),
            "pyramids": (", ".join(a["pyramids"]) if a.get("pyramids") else ("?" if a.get("pyramids") is None else "—")),
            "Genius": "0 (3+ pyramids)" if a.get("genius_zero") else "",
            "watch": a.get("watch") or "", "needs description": ", ".join(a.get("paperwork") or []),
            "tag": a.get("tag"), "batch": a.get("batch")} for a in items])
        st.dataframe(df, hide_index=True, width="stretch", height=min(42 + 35 * len(df), 600),
                     column_config={"alpha": st.column_config.TextColumn("alpha")})
        stars = [a for a in items if a["alpha_id"] in best]
        theme.section("Copy the IDs (★ picks, in order)")
        st.code("\n".join(a["alpha_id"] for a in stars), language=None)
        pick = st.selectbox("Open on BRAIN", [a["alpha_id"] for a in items], key="pa_open")
        st.link_button("Open on BRAIN", f"{PLATFORM_URL}/alpha/{pick}", icon=":material/open_in_new:")
        with st.expander("Text for Claude"):
            st.code(passed.to_text(items), language=None)
    _table()


def page_nearpass():
    theme.page_title("Near passers", "Alphas one small fix away from submittable, the siblings that would clash once "
                                     "one is submitted, and targeted tune sims.")
    c = st.columns([1.2, 1.2, 1.2, 1.4])
    cm = c[0].slider("Correlation margin", 0.0, 0.08, 0.03, 0.005, format="%.3f",
                     help="Count prod/self corr as near if it's at most this much over 0.70 (0.03 → up to 0.73).")
    rm = c[1].slider("Sharpe-type margin", 0.0, 0.25, 0.10, 0.01, format="%.2f",
                     help="IS ladder, 2Y, Sharpe, fitness, sub-universe, regions: near if at most this share short "
                          "(0.10 → 1.43 vs a 1.58 cutoff counts).")
    regions = sorted({(r.get("settings") or {}).get("region") for r in store.list_alphas(["DONE"], limit=20000)} - {None})
    reg = c[2].multiselect("Regions", regions, default=[], placeholder="All")
    show_far = c[3].toggle("Show far misses too", False)
    rows = [r for r in store.list_alphas(["DONE"], limit=20000)
            if not reg or (r.get("settings") or {}).get("region") in reg]
    items = nearpass.near_passers(rows, cm, rm, include_far=show_far)
    if not items:
        st.info("No near-passers with these margins. Widen the margins, or run Full check on more alphas: "
                "correlation only appears after a check.", icon=":material/search_off:")
        return
    ids = [a["alpha_id"] for a in items]
    corr = analysis.pnl_correlation(ids) if len(ids) > 1 else None
    groups = nearpass.sibling_groups(items, corr)
    best = nearpass.pick_best(items, groups)
    lib = [x for x in store.get_library() if (x.get("status") or "ACTIVE") == "ACTIVE"]
    pool = [x["id"] for x in lib if not reg or x.get("region") in reg]
    pool += [r["alpha_id"] for r in store.list_alphas(["DONE"], limit=20000) if r.get("submitted") and r.get("alpha_id")]
    twin = nearpass.max_corr_vs_pool(ids, sorted(set(pool)))

    k = st.columns(4)
    for i, t in enumerate(["Ready", "Near: 1 fix", "Needs check", "Near: 2 fixes"]):
        k[i].metric(t, sum(a["tier"] == t for a in items))
    st.caption("**Ready** = passes every check incl. correlation. **Needs check** = sim gates pass, correlation not "
               "checked yet. **Near** = every blocker is within your margins. Groups (G1, G2…) are siblings whose PnL "
               "moves together (local estimate): submit the ★ one first, the rest will likely fail self-correlation "
               "after it.")
    df = pd.DataFrame([{
        "": "★" if a["alpha_id"] in best else "", "group": f"G{groups.get(a['alpha_id'])}", "tier": a["tier"],
        "alpha": a["alpha_id"], "tag": a["tag"], "region": a["region"], "Sharpe": a["sharpe"], "Fitness": a["fitness"],
        "blocking": a["blocking"] or "—", "watch (warnings)": a["watch"] or "—",
        "closest submitted": (f"{twin[a['alpha_id']][0]:.2f} {twin[a['alpha_id']][1]}" if a["alpha_id"] in twin else "—"),
        "paperwork": ", ".join(a["paperwork"]) or "—"} for a in items])
    st.dataframe(df, hide_index=True, width="stretch", height=min(42 + 35 * len(df), 560))

    theme.section("Tune one")
    pick = st.selectbox("Alpha", ids, format_func=lambda i: next(
        f"{a['tier']} · {a['alpha_id']} · {a['tag'] or ''} · {a['blocking'] or 'no blockers'}" for a in items
        if a["alpha_id"] == i))
    a = next(x for x in items if x["alpha_id"] == pick)
    row = store.find_by_alpha_id(pick)
    for f in a["fixes"]:
        st.markdown(f"- {f}")
    if a["pending"]:
        st.info(f"{', '.join(a['pending'])} still pending: open it on Results and press **Full check**.")
    if row:
        tv = nearpass.tune_variants(row, a)
        if tv:
            st.dataframe(pd.DataFrame([{"sim": v["suffix"], "why": v["why"]} for v in tv]), hide_index=True,
                         width="stretch")
            if st.button(f"Queue these {len(tv)} tune sims", type="primary", key=f"np_tune_{pick}",
                         icon=":material/tune:"):
                its = [{"expression": row["expression"], "settings": v["settings"],
                        "tag": (row.get("tag") or pick) + "-" + v["suffix"], "mechanism": "near-pass tune",
                        "rationale": v["why"]} for v in tv]
                made, dup, _ = enqueue(its, (row.get("batch") or "near") + "-tune", False, "nearpass")
                st.success(f"Queued {made} ({dup} already simulated) in batch '{(row.get('batch') or 'near')}-tune'.")
        st.caption("Overfitting guard: a tune that clears a gate by a hair often fails out of sample. Prefer a "
                   "variant that passes with room to spare, and keep the economic idea unchanged.")
    theme.section("Send to Claude")
    st.code(nearpass.to_text(items, groups, best), language=None)
    if load_token() and st.button("Push this list to the Claude link", key="np_push", icon=":material/north_east:"):
        try:
            gh_repo().put_file("outbox/nearpass.txt", nearpass.to_text(items, groups, best), "near-passers")
            st.success("Pushed to outbox/nearpass.txt.")
        except Exception as e:  # noqa: BLE001
            st.error(str(e))


SERVER_CMD = "curl -fsSL https://raw.githubusercontent.com/Gareth229/alpha-factory-app/main/server/install.sh | bash"


def page_server():
    theme.page_title("Cloud server", "Run the engine 24/7 on a small server, so sims keep going with your laptop "
                                     "off and you can work from your phone anywhere.")
    if keystore.server_mode():
        st.success("This copy is running on your cloud server. It restarts itself after updates and reboots.",
                   icon=":material/cloud_done:")
    else:
        theme.section("1 · Get a server (one time, about 15 minutes)")
        st.markdown(
            "**Free:** [Oracle Cloud Always Free](https://www.oracle.com/cloud/free/). Sign up (a card is asked "
            "for to verify you, not charged), then **Create instance** → Image **Ubuntu 24.04** → Shape "
            "**Ampere A1** (up to 4 cores and 24 GB free) → *Save private key* → **Create**. Note its public IP.\n\n"
            "**If Oracle has no free capacity in your region:** a basic Ubuntu server from Hetzner (about €4 a "
            "month) or DigitalOcean (about $6 a month) works the same way.")
        theme.section("2 · Install Alpha Factory on it (one command)")
        st.markdown("Open **Terminal** on Windows and connect (use your key file and the server's IP):")
        st.code("ssh -i C:\\path\\to\\key.key ubuntu@<server-ip>", language=None)
        st.markdown("Then paste this and press Enter:")
        st.code(SERVER_CMD, language="bash")
        st.markdown(
            "It installs everything, asks you to choose a **PIN**, and shows a **Tailscale login link**: open it and "
            "sign in with the same Tailscale account as your phone and laptop. At the end it prints your "
            "app's private address, like `https://my-server.tail1234.ts.net`.")
        theme.section("3 · Open it on your phone and laptop")
        st.markdown(
            "Open that address on your phone and install it (**Phone app** page, step 4). On the laptop, open the "
            "same address in your browser. Sign in to BRAIN **inside the server's app** (the face check opens on "
            "your phone).")

    theme.section("Move your work to the server" if not keystore.server_mode() else "Bring your work from the laptop")
    c = st.columns(2)
    with c[0]:
        st.markdown("**1. Download a backup** (on the laptop): every sim, result, label and setting. Passwords and "
                    "keys are not included.")
        if st.button("Prepare backup", key="bk_make", icon=":material/inventory_2:"):
            st.session_state["bk_blob"] = backup.make_backup()
        if st.session_state.get("bk_blob"):
            st.download_button("Download backup", st.session_state["bk_blob"], type="primary",
                               file_name=f"alpha-factory-backup-{time.strftime('%Y%m%d-%H%M')}.zip",
                               mime="application/zip", icon=":material/download:")
    with c[1]:
        st.markdown("**2. Restore it** (in the server's app): replaces that copy's data. Its old data is kept in "
                    "a backup folder.")
        up = st.file_uploader("Backup zip", type=["zip"], key="bk_up", label_visibility="collapsed")
        if up is not None:
            if worker().alive():
                st.warning("Stop the runner first (Run page), then restore.")
            elif st.button("Restore and restart", type="primary", key="bk_restore", icon=":material/restore:"):
                try:
                    st.success(backup.restore_backup(up.getvalue()) + " Restarting...")
                    time.sleep(2)
                    updater.restart_now(resume=RT["worker"].alive())
                except Exception as e:  # noqa: BLE001
                    st.error(str(e))
    st.warning("**Run one engine for Claude's batches.** Once the server's **Claude link** is set up, switch **Sync "
               "on** off on the laptop (Claude link page). Otherwise both copies would run the same batches and use "
               "double sims.", icon=":material/sync_problem:")
    st.caption("Security: the app listens only inside the server. It is reachable only from devices signed in to "
               "your own Tailscale account, over HTTPS, and every visit asks for the PIN. On the server, passwords "
               "and keys are kept in a file only the app's user can read.")


PAGES = {
    "Start": page_start, "Connect": page_connect, "Factory": page_factory, "SuperAlpha": page_super,
    "Import from Claude": page_import, "My BRAIN": page_library,
    "Run": page_run, "Results": page_results, "Send to Claude": page_export, "Submit": page_submit,
    "Pool": page_pool, "Claude link": page_link, "Log": page_log,
    "Ask AI": page_ai, "AI settings": page_ai_settings,
    "Template sweep": page_sweep, "Appearance": page_appearance, "PowerPool": page_powerpool, "Insights": page_insights,
    "SPC": page_spc, "BRAIN feed": page_feed, "Guide": page_guide, "Setup": page_setup, "Share": page_share, "Tip": page_tip,
    "Phone": page_phone, "Cloud server": page_server, "Near passers": page_nearpass, "Ready to submit": page_passed,
}
NAV = [  # left rail: (group, [(page, icon, label)])
    ("Research", [("Start", ":material/home:", "Home"), ("Factory", ":material/science:", "Factory"),
                  ("Template sweep", ":material/view_week:", "Template sweep"),
                  ("PowerPool", ":material/bolt:", "PowerPool"),
                  ("Import from Claude", ":material/content_paste:", "Import"), ("Run", ":material/play_circle:", "Run"),
                  ("Results", ":material/monitoring:", "Results"),
                  ("Ready to submit", ":material/verified:", "Ready to submit"),
                  ("Near passers", ":material/target:", "Near passers"),
                  ("Insights", ":material/insights:", "Insights")]),
    ("Combine and submit", [("SuperAlpha", ":material/join_inner:", "SuperAlpha"),
                            ("Submit", ":material/task_alt:", "Submit")]),
    ("Competitions", [("SPC", ":material/trophy:", "SPC hub"), ("BRAIN feed", ":material/campaign:", "BRAIN feed")]),
    ("Your pool", [("My BRAIN", ":material/cloud_download:", "My BRAIN"), ("Pool", ":material/hub:", "Pool")]),
    ("AI", [("Ask AI", ":material/auto_awesome:", "Ask AI"), ("AI settings", ":material/tune:", "AI settings"),
            ("Send to Claude", ":material/north_east:", "Send to Claude"),
            ("Claude link", ":material/sync_alt:", "Claude link")]),
    ("Share", [("Share", ":material/ios_share:", "Share"), ("Guide", ":material/menu_book:", "Guide"),
               ("Tip", ":material/coffee:", "Toa chai 😂")]),
    ("System", [("Setup", ":material/checklist:", "Setup"), ("Connect", ":material/key:", "Connect"),
                ("Phone", ":material/smartphone:", "Phone app"),
                ("Cloud server", ":material/cloud:", "Cloud server"),
                ("Appearance", ":material/palette:", "Appearance"), ("Log", ":material/receipt_long:", "Log")]),
]


pwa_head()
pin_gate()
st.session_state.setdefault("page", "Start")
page = st.session_state["page"]
if page not in PAGES:
    page = st.session_state["page"] = "Start"

with st.sidebar:
    for group, items in NAV:
        theme.rail_group(group)
        for name, icon, label in items:
            st.button(label, key=f"nav_{name}", icon=icon, width="stretch", on_click=go, args=(name,),
                      type="primary" if page == name else "secondary")
    st.markdown(f'<div class="af-rail-status">{theme.chips(status_items()[:4], align="start")}</div>', unsafe_allow_html=True)
    _sup = "<br>⭐ Supporter" if tipjar.is_supporter(store.kv_get("tipjar", None) or {}) else "<br>😂☕ Toa chai: see Share"
    st.markdown(f'<div class="af-rail-foot">{theme.APP_NAME} · v{__version__}<br>{theme.ATTRIBUTION}{_sup}</div>',
                unsafe_allow_html=True)

# the alpha a page opened on the previous run (detail() sets ai_focus); the Ask AI button reads it
st.session_state["ai_focus_last"] = st.session_state.pop("ai_focus", None)

# v3.7.5: floating round "Ask anything" button, bottom-right on every page (CSS: .st-key-qa_fab in theme.py)
if page != "Ask AI":
    with st.container(key="qa_fab"):
        if st.button("Ask anything", icon=":material/auto_awesome:", type="primary", key="qa_open",
                     help="Ask any question without leaving this page. It sees this page and the alpha you opened."):
            quick_ask(page)

with st.container(key="topbar"):
    c_brand, c_prompt, c_more, c_guide = st.columns([2.3, 5.0, 1.45, 1.2], vertical_alignment="center", gap="small")
    c_brand.markdown(theme.brand(), unsafe_allow_html=True)
    if page != "Ask AI":
        prompt_bar(c_prompt)
    with c_more.popover("Requests", icon=":material/forum:", width="stretch"):
        req = st.text_area("Ask for an improvement", key="imp_req", height=110,
                           placeholder="What should the app do better?")
        if gh_repo() is None:   # v4.1: shared copies send requests to the developer as a GitHub issue
            from urllib.parse import quote
            _pub = (updater.update_config().get("public_repo") or "Gareth229/alpha-factory-app").strip()
            _url = (f"https://github.com/{_pub}/issues/new?title={quote('Request: ' + (req.strip()[:60] or 'improvement'))}"
                    f"&body={quote((req.strip() or '') + chr(10) + chr(10) + 'App version: ' + __version__)}")
            st.link_button("Send request to Dreams", _url, icon=":material/send:", disabled=not req.strip())
            st.caption("Opens a short form on GitHub (free account needed). The developer reads every request.")
        elif st.button("Send request", key="imp_send", disabled=not req.strip(), icon=":material/send:"):
            try:
                st.success(sync().send_request(req.strip()))
            except Exception as e:  # noqa: BLE001
                st.error(f"Couldn't send: {e}")
        st.divider()
        st.markdown("**Research brief for Claude**")
        st.caption("Leave a box on *Claude picks* and Claude chooses (e.g. an easier, less crowded dataset).")
        regions = ["Claude picks"] + [r for r in REGION_PRESETS]
        b_reg = st.selectbox("Region", regions, key="brief_region")
        b_uni = st.text_input("Universe", value="Claude picks", key="brief_universe")
        b_ds = st.text_input("Dataset ID", value="Claude picks", key="brief_dataset")
        b_mode = st.selectbox("Mode", ["Claude picks", "single-dataset", "multi-dataset"], key="brief_mode")
        b_notes = st.text_area("Notes", key="brief_notes", height=70, placeholder="Theme, turnover target, anything to avoid")
        if st.button("Send brief", key="brief_send", icon=":material/science:"):
            try:
                st.success(sync().send_brief(b_reg, b_uni, b_ds, b_mode, b_notes))
            except Exception as e:  # noqa: BLE001
                st.error(f"Couldn't send: {e}")
    with c_guide.popover("Guide", icon=":material/menu_book:", width="stretch"):
        st.markdown(HELP.get(page, ""))

flash_banner()
_maint_on, _maint_msg = maint_now()
if _maint_on:
    st.warning(f"🛠️ {_maint_msg}", icon=":material/construction:")
    if RT["worker"].alive() and not RT["worker"].stopping():
        store.kv_set("runner_user_stopped", True)
        RT["worker"].stop()     # finishes running sims, then holds until the window ends
if page != "Tip":
    tip_watch(page)
PAGES[page]()
theme.footer(__version__)
