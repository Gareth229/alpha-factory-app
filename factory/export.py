"""Results -> one compact block to paste back to Claude (and CSV)."""
from __future__ import annotations

import csv
import io
import time

from .gates import all_fails, live_stats, platform_fails


def _f(x, pct=False, nd=2):
    if x is None:
        return "-"
    return f"{x * 100:.{nd - 1}f}" if pct else f"{x:.{nd}f}"


def settings_short(s: dict) -> str:
    return (f"{s.get('region')}/{s.get('universe')} D{s.get('delay')} dec{s.get('decay')} "
            f"tr{s.get('truncation')} {s.get('neutralization')} MT{s.get('maxTrade', '-')}")


def code_text(r: dict) -> str:
    """One-line code for a row. SuperAlphas show both parts."""
    if (r.get("kind") or "REGULAR").upper() == "SUPER":
        return (f"[SUPER] selection: {(r.get('selection') or '').replace(chr(10), ' ')} || "
                f"combo: {r['expression'].replace(chr(10), ' ')}")
    return r["expression"].replace("\n", " ")


def to_claude(rows: list[dict], title: str = "") -> str:
    lines = [f"#BRAIN-RESULTS {title} exported {time.strftime('%Y-%m-%d %H:%M')} n={len(rows)}",
             "# tag | alpha_id | settings | Sh | Fit | TO% | Ret% | DD% | Mgn bps | 2Y~ | live (from, yrs, Sh) | "
             "invest. constrained Sh/Fit/Ret%/TO% (Max Trade OFF sims) | fails | mechanism | expr"]
    for r in rows:
        m = r.get("metrics") or {}
        s = r.get("settings") or {}
        if r.get("status") != "DONE":
            lines.append(f"{r.get('tag') or r['id']} | - | {settings_short(s)} | {r.get('status')}: "
                         f"{(r.get('error') or '')[:160]} | {code_text(r)}")
            continue
        fails = all_fails(r)
        mg = m.get("margin")
        live = "-"
        try:
            from .worker import load_pnl
            ls = live_stats(load_pnl(r["alpha_id"])) if r.get("alpha_id") else None
            if ls:
                live = f"{ls['from']} {ls['years']}y {_f(ls['sharpe'])}" + (" FLAT-START" if ls["flat_years"] >= 1 else "")
        except Exception:  # noqa: BLE001
            pass
        lines.append(" | ".join([
            str(r.get("tag") or r["id"]), str(r.get("alpha_id") or "-"), settings_short(s),
            _f(m.get("sharpe")), _f(m.get("fitness")), _f(m.get("turnover"), True), _f(m.get("returns"), True),
            _f(m.get("drawdown"), True), "-" if mg is None else f"{mg * 1e4:.1f}",
            _f(r.get("two_year_sharpe")), live, _ic(m), ",".join(fails) or "none",
            (r.get("mechanism") or "-") + (f" {r['sign_note']}" if r.get("sign_note") else ""),
            code_text(r),
        ]))
    return "\n".join(lines)


def _ic(m: dict) -> str:
    if m.get("ic_sharpe") is None:
        return "-"
    return f"IC {_f(m.get('ic_sharpe'))}/{_f(m.get('ic_fitness'))}/{_f(m.get('ic_returns'), True)}/{_f(m.get('ic_turnover'), True)}"


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["row", "tag", "batch", "alpha_id", "status", "region", "universe", "delay", "decay", "truncation",
                "neutralization", "sharpe", "fitness", "turnover", "returns", "drawdown", "margin", "two_year_sharpe",
                "platform_fails", "mechanism", "sign_note", "expression", "error", "kind", "selection", "labels",
                "ic_sharpe", "ic_fitness", "ic_returns", "ic_turnover"])
    for r in rows:
        m, s = r.get("metrics") or {}, r.get("settings") or {}
        w.writerow([r["id"], r.get("tag"), r.get("batch"), r.get("alpha_id"), r.get("status"), s.get("region"),
                    s.get("universe"), s.get("delay"), s.get("decay"), s.get("truncation"), s.get("neutralization"),
                    m.get("sharpe"), m.get("fitness"), m.get("turnover"), m.get("returns"), m.get("drawdown"),
                    m.get("margin"), r.get("two_year_sharpe"), ";".join(platform_fails(r.get("checks"))),
                    r.get("mechanism"), r.get("sign_note"), r["expression"], r.get("error"),
                    r.get("kind") or "REGULAR", r.get("selection") or "", r.get("labels") or "",
                    m.get("ic_sharpe"), m.get("ic_fitness"), m.get("ic_returns"), m.get("ic_turnover")])
    return buf.getvalue()
