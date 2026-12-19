"""Share research with other consultants: a self-contained HTML report, CSV, Markdown, or JSON Lines that another
copy of the app can import. Expressions are hidden by default: an alpha's code is your edge, and BRAIN's terms may
limit sharing it, so including it is an explicit choice."""
from __future__ import annotations

import html
import json
import time

from .export import settings_short
from .gates import all_fails, overall

COLS = [("Sharpe", "sharpe", "{:.2f}"), ("Fitness", "fitness", "{:.2f}"), ("Turnover", "turnover", "{:.1%}"),
        ("Returns", "returns", "{:.1%}"), ("Drawdown", "drawdown", "{:.1%}"), ("Margin bps", "margin", "{:.1f}")]


def _fmt(v, f):
    if v is None:
        return "-"
    try:
        return f.format(v)
    except (ValueError, TypeError):
        return str(v)


def _metric(r: dict, key: str):
    m = r.get("metrics") or {}
    v = m.get(key)
    if key == "margin" and v is not None:
        return v * 1e4  # BRAIN reports margin as a fraction
    return v


def _code(r: dict) -> str:
    if (r.get("kind") or "REGULAR").upper() == "SUPER":
        return f"selection: {r.get('selection') or ''}\ncombo: {r.get('expression') or ''}"
    return r.get("expression") or ""


def summary(rows: list[dict]) -> dict:
    done = [r for r in rows if r.get("status") == "DONE"]
    passes = [r for r in done if overall(r).startswith("PASS")]
    sh = sorted((r.get("metrics") or {}).get("sharpe") or 0 for r in done)
    return {"alphas": len(rows), "simulated": len(done), "passing": len(passes),
            "median_sharpe": sh[len(sh) // 2] if sh else None}


def to_html(rows: list[dict], title: str, author: str = "", note: str = "", include_code: bool = False) -> str:
    s = summary(rows)
    head = "".join(f"<th>{c}</th>" for c, _, _ in COLS)
    body = []
    for r in rows:
        v = overall(r) or r.get("status", "")
        cls = "pass" if v.startswith("PASS") else ("fail" if v == "FAIL" else "")
        fails = ", ".join(all_fails(r)) if v == "FAIL" else ""
        cells = "".join(f"<td class='n'>{_fmt(_metric(r, k), f)}</td>" for _, k, f in COLS)
        code = (f"<tr class='code'><td colspan='{len(COLS) + 4}'><pre>{html.escape(_code(r))}</pre></td></tr>"
                if include_code else "")
        body.append(f"<tr><td>{html.escape(str(r.get('tag') or r.get('id')))}</td>"
                    f"<td>{html.escape(r.get('alpha_id') or '-')}</td>"
                    f"<td>{html.escape(settings_short(r.get('settings') or {}))}</td>{cells}"
                    f"<td><span class='v {cls}'>{html.escape(v)}</span> <small>{html.escape(fails)}</small></td></tr>"
                    f"{code}")
    when = time.strftime("%Y-%m-%d %H:%M")
    by = f" · {html.escape(author)}" if author else ""
    note_html = f"<p class='note'>{html.escape(note)}</p>" if note else ""
    med = f"{s['median_sharpe']:.2f}" if s["median_sharpe"] is not None else "-"
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)}</title>
<style>
:root{{--bg:#081426;--panel:#0E1D33;--hair:#1C3150;--ink:#E6EDF7;--muted:#8597B0;--acc:#5B8FD1;--pass:#4FBF8F;--fail:#E57373}}
*{{box-sizing:border-box}} body{{margin:0;background:linear-gradient(180deg,#0B1A30,#060E1C);color:var(--ink);
font:15px/1.5 Inter,Segoe UI,system-ui,sans-serif;padding:40px 24px}} main{{max-width:1180px;margin:0 auto}}
h1{{font-size:28px;margin:0 0 4px;letter-spacing:-.01em}} .sub{{color:var(--muted);margin:0 0 24px}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:24px}}
.kpi{{background:var(--panel);border:1px solid var(--hair);border-radius:14px;padding:14px 16px}}
.kpi b{{display:block;font:600 24px/1.2 'JetBrains Mono',ui-monospace,monospace}} .kpi span{{color:var(--muted);font-size:12px;
text-transform:uppercase;letter-spacing:.08em}} .note{{background:var(--panel);border-left:3px solid var(--acc);padding:10px 14px;
border-radius:8px}} .wrap{{overflow-x:auto;border:1px solid var(--hair);border-radius:14px}}
table{{width:100%;border-collapse:collapse;font-size:13px}} th,td{{padding:9px 12px;border-bottom:1px solid var(--hair);text-align:left;
white-space:nowrap}} th{{color:var(--muted);font-weight:500;background:#0B1830;position:sticky;top:0}}
td.n{{text-align:right;font-family:'JetBrains Mono',ui-monospace,monospace}} .v{{font-weight:600}} .v.pass{{color:var(--pass)}}
.v.fail{{color:var(--fail)}} small{{color:var(--muted)}} tr.code td{{background:#0A1628}} pre{{margin:0;white-space:pre-wrap;
color:#BFD3EE;font:12px/1.5 'JetBrains Mono',ui-monospace,monospace}} footer{{color:var(--muted);font-size:12px;margin-top:20px;
display:flex;justify-content:space-between}} @media(max-width:700px){{.kpis{{grid-template-columns:repeat(2,1fr)}}}}
</style></head><body><main>
<h1>{html.escape(title)}</h1><p class="sub">Shared from Streamlit Alpha Factory · {when}{by}</p>{note_html}
<div class="kpis"><div class="kpi"><span>Alphas</span><b>{s['alphas']}</b></div>
<div class="kpi"><span>Simulated</span><b>{s['simulated']}</b></div><div class="kpi"><span>Pass every gate</span>
<b>{s['passing']}</b></div><div class="kpi"><span>Median Sharpe</span><b>{med}</b></div></div>
<div class="wrap"><table><thead><tr><th>Tag</th><th>Alpha ID</th><th>Settings</th>{head}<th>Verdict</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></div>
<footer><span>In-sample BRAIN results. Not investment advice.</span><span>Streamlit Alpha Factory · Developed by Dreams</span></footer>
</main></body></html>"""


def to_markdown(rows: list[dict], title: str, include_code: bool = False) -> str:
    lines = [f"# {title}", "", "| Tag | Alpha ID | Settings | " + " | ".join(c for c, _, _ in COLS) + " | Verdict |",
             "|" + "---|" * (len(COLS) + 4)]
    for r in rows:
        cells = " | ".join(_fmt(_metric(r, k), f) for _, k, f in COLS)
        lines.append(f"| {r.get('tag') or r.get('id')} | {r.get('alpha_id') or '-'} | "
                     f"{settings_short(r.get('settings') or {})} | {cells} | {overall(r) or r.get('status')} |")
    if include_code:
        lines += ["", "## Code", ""]
        for r in rows:
            lines += [f"**{r.get('tag') or r.get('id')}**", "", "```", _code(r), "```", ""]
    return "\n".join(lines) + "\n"


def to_jsonl(rows: list[dict]) -> str:
    """Importer format (Import page of another copy of the app). Always carries the code: that's its purpose."""
    out = []
    for r in rows:
        s = r.get("settings") or {}
        d = {"tag": r.get("tag") or str(r.get("id")), "region": s.get("region"), "universe": s.get("universe"),
             "delay": s.get("delay"), "decay": s.get("decay"), "truncation": s.get("truncation"),
             "neutralization": s.get("neutralization"), "maxTrade": s.get("maxTrade"),
             "mechanism": r.get("mechanism") or "", "rationale": r.get("rationale") or ""}
        if (r.get("kind") or "REGULAR").upper() == "SUPER":
            d.update(type="SUPER", selection=r.get("selection") or "", combo=r.get("expression") or "")
        else:
            d["expr"] = r.get("expression") or ""
        out.append(json.dumps({k: v for k, v in d.items() if v not in (None, "")}))
    return "\n".join(out) + "\n"
