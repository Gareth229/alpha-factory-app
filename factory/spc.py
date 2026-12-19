"""Systematic Prediction Challenge (SPC) helpers: prompt builder, output validator, overlap tracker.

SPC rules (BRAIN support pages, Dec 2026): a prompt is a text thesis that an LLM turns into a JSON array of
global stocks. Each row: company_name, ticker, isin, mic, confidence_score (-1..1, sign = long/short),
investment_horizon (int trading days, < 60) and return_prediction (positive, over that same horizon).
Max 10,000 chars of prompt text, must run within 32k tokens, ~50 stocks per prompt, ~300 distinct stocks across
all prompts with little overlap, max 50 active prompts and 50 submissions a day. Submission stays manual.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import date

from . import store

MODELS = ["Claude", "GPT", "Gemini", "DeepSeek", "Kimi", "Qwen3", "GLM", "Llama", "Minimax", "Mistral"]
FREQUENCIES = ["Daily", "Weekly", "Monthly", "Quarterly"]
KEYS = ["company_name", "ticker", "isin", "mic", "confidence_score", "investment_horizon", "return_prediction"]
MAX_PROMPT_CHARS = 10_000
MAX_VERSION_CHARS = 100
MAX_ACTIVE = 50
MAX_PER_DAY = 50
TARGET_DISTINCT = 300
RECOMMENDED_STOCKS = 50
TOKEN_LIMIT = 32_000
KV_KEY = "spc_prompts"

# Common ISO 10383 exchange codes. A code missing from this list is only a warning: the list is not complete.
KNOWN_MICS = {
    # Americas
    "XNAS", "XNGS", "XNCM", "XNMS", "XNYS", "ARCX", "XASE", "BATS", "XTSE", "XTSX", "NEOE", "XMEX", "BVMF", "XBUE",
    "XSGO", "XBOG", "XLIM",
    # Europe
    "XLON", "XETR", "XFRA", "XPAR", "XAMS", "XBRU", "XLIS", "XMIL", "XMAD", "XSWX", "XVTX", "XSTO", "XCSE", "XHEL",
    "XOSL", "XICE", "XDUB", "XWBO", "XWAR", "XPRA", "XBUD", "XATH", "XIST", "XMOS", "XLUX",
    # Asia-Pacific
    "XTKS", "XOSE", "XNGO", "XHKG", "XSHG", "XSHE", "XKRX", "XKOS", "XTAI", "ROCO", "XSES", "XASX", "XNZE", "XBOM",
    "XNSE", "XIDX", "XKLS", "XBKK", "XPHS", "XHNX", "XSTC",
    # Middle East / Africa
    "XTAE", "XSAU", "XDFM", "XADS", "DSMD", "XKUW", "XJSE", "XCAI", "XCAS", "XNAI",
}
_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_MIC_RE = re.compile(r"^[A-Z0-9]{4}$")


# ----------------------------------------------------------------------------------------------- identifiers
def isin_check_digit(first11: str) -> int:
    """ISO 6166 check digit: letters become 10..35, then the Luhn sum over the digit string."""
    digits = "".join(str(int(c, 36)) for c in first11.upper())
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:  # rightmost digit is doubled
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (10 - total % 10) % 10


def isin_problem(isin) -> str:
    """'' if the ISIN is structurally valid, otherwise a short reason."""
    if not isinstance(isin, str) or not isin.strip():
        return "ISIN is missing"
    s = isin.strip()
    if s != isin:
        return "ISIN has spaces around it"
    if len(s) != 12:
        return f"ISIN must be 12 characters (has {len(s)})"
    if s.upper() != s:
        return "ISIN must be upper case"
    if not _ISIN_RE.match(s):
        return "ISIN must be 2 letters, 9 letters/digits, then 1 digit"
    if isin_check_digit(s[:11]) != int(s[11]):
        return f"ISIN check digit is wrong (expected {isin_check_digit(s[:11])})"
    return ""


def mic_problem(mic) -> tuple[str, str]:
    """(error, warning) for a MIC code."""
    if not isinstance(mic, str) or not mic.strip():
        return "MIC is missing", ""
    if not _MIC_RE.match(mic):
        return f"MIC must be 4 upper-case letters/digits (got '{mic}')", ""
    if mic not in KNOWN_MICS:
        return "", f"MIC {mic} is not in the app's list of common exchanges; confirm it on iso20022.org"
    return "", ""


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ----------------------------------------------------------------------------------------------- output check
def parse_output(text: str) -> tuple[list | None, list[str], list[str]]:
    """Parse a sample output. Returns (rows or None, errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []
    raw = (text or "").strip()
    if not raw:
        return None, ["Paste the JSON output first."], []
    body = raw
    if body.startswith("```"):
        warnings.append("Remove the ``` code fence: paste only the JSON array.")
        body = re.sub(r"^```[a-zA-Z]*\s*", "", body)
        body = re.sub(r"\s*```$", "", body).strip()
    try:
        data = json.loads(body)
    except ValueError:
        start, end = body.find("["), body.rfind("]")
        if start == -1 or end <= start:
            return None, ["Not valid JSON, and no [ ... ] array found."], warnings
        try:
            data = json.loads(body[start:end + 1])
        except ValueError as e:
            return None, [f"Not valid JSON: {e}"], warnings
        errors.append("There is text around the JSON array. The prompt must make the model output the array only.")
    if not isinstance(data, list):
        return None, errors + ["The output must be a JSON array [ ... ] of objects."], warnings
    return data, errors, warnings


def validate_output(text: str) -> dict:
    """Check an SPC output against the published format. Errors block validation; warnings are advice."""
    rows, errors, warnings = parse_output(text)
    report = {"ok": False, "errors": errors, "warnings": warnings, "rows": [], "stats": {}}
    if rows is None:
        return report
    if not rows:
        errors.append("The array is empty.")
        return report

    table = []
    seen_isin: dict[str, int] = {}
    seen_tkr: dict[tuple, int] = {}
    for i, r in enumerate(rows, 1):
        probs: list[str] = []
        if not isinstance(r, dict):
            errors.append(f"Row {i} is not an object.")
            continue
        missing = [k for k in KEYS if k not in r]
        extra = [k for k in r if k not in KEYS]
        if missing:
            probs.append("missing " + ", ".join(missing))
        if extra:
            warnings.append(f"Row {i} has extra keys ({', '.join(extra)}); remove them.")
        for k in ("company_name", "ticker"):
            if k in r and (not isinstance(r[k], str) or not r[k].strip()):
                probs.append(f"{k} must be non-empty text")
        if "isin" in r:
            p = isin_problem(r["isin"])
            if p:
                probs.append(p)
            elif r["isin"] in seen_isin:
                warnings.append(f"Row {i} repeats the ISIN of row {seen_isin[r['isin']]} ({r['isin']}).")
            else:
                seen_isin[r["isin"]] = i
        if "mic" in r:
            err, warn = mic_problem(r["mic"])
            if err:
                probs.append(err)
            if warn:
                warnings.append(f"Row {i}: {warn}")
        if isinstance(r.get("ticker"), str) and isinstance(r.get("mic"), str):
            key = (r["ticker"].strip().upper(), r["mic"])
            if key in seen_tkr:
                warnings.append(f"Row {i} repeats ticker {key[0]} on {key[1]} (row {seen_tkr[key]}).")
            else:
                seen_tkr[key] = i
        cs = r.get("confidence_score")
        if "confidence_score" in r:
            if not _num(cs):
                probs.append("confidence_score must be a number")
            elif not -1 <= cs <= 1:
                probs.append("confidence_score must be between -1 and 1")
        hz = r.get("investment_horizon")
        if "investment_horizon" in r:
            if not _num(hz):
                probs.append("investment_horizon must be a whole number of days")
            else:
                if isinstance(hz, float):
                    if hz.is_integer():
                        warnings.append(f"Row {i}: write investment_horizon as {int(hz)}, not {hz}.")
                    else:
                        probs.append("investment_horizon must be a whole number of days")
                if hz >= 60:
                    probs.append("investment_horizon must be under 60 days")
                elif hz < 1:
                    probs.append("investment_horizon must be at least 1 day")
        rp = r.get("return_prediction")
        if "return_prediction" in r:
            if not _num(rp):
                probs.append("return_prediction must be a number")
            elif rp <= 0:
                probs.append("return_prediction must be positive (direction comes from confidence_score)")
            elif rp >= 1:
                warnings.append(f"Row {i}: return_prediction {rp} looks like a percent; 0.045 means 4.5%.")
            elif rp > 0.4:
                warnings.append(f"Row {i}: return_prediction {rp:.0%} in under 60 days is extreme; check it.")
        if probs:
            errors.extend(f"Row {i} ({r.get('ticker') or r.get('company_name') or '?'}): {p}" for p in probs)
        table.append({**{k: r.get(k) for k in KEYS}, "problems": "; ".join(probs)})

    report["rows"] = table
    good = [t for t in table if not t["problems"]]
    cs_vals = [t["confidence_score"] for t in good if _num(t["confidence_score"])]
    hz_vals = [t["investment_horizon"] for t in good if _num(t["investment_horizon"])]
    rp_vals = [t["return_prediction"] for t in good if _num(t["return_prediction"])]
    n = len(table)
    if n > 1 and len(set(hz_vals)) == 1:
        warnings.append("Every row has the same investment_horizon. BRAIN asks for a horizon tied to each "
                        "stock's catalyst, not one default number.")
    if n > 1 and len(set(rp_vals)) == 1:
        warnings.append("Every row has the same return_prediction; make it specific to each stock and horizon.")
    if n < 10:
        warnings.append(f"Only {n} stocks. BRAIN recommends about {RECOMMENDED_STOCKS} per prompt.")
    elif n > 100:
        warnings.append(f"{n} stocks is a lot for one run; about {RECOMMENDED_STOCKS} keeps it inside the 32k "
                        "token limit.")
    zero = sum(1 for c in cs_vals if c == 0)
    if zero:
        warnings.append(f"{zero} row(s) have confidence_score 0, which means no position.")
    report["stats"] = {
        "stocks": n,
        "valid_rows": len(good),
        "longs": sum(1 for c in cs_vals if c > 0),
        "shorts": sum(1 for c in cs_vals if c < 0),
        "zero": zero,
        "gross": round(sum(abs(c) for c in cs_vals), 2),
        "net": round(sum(cs_vals), 2),
        "avg_horizon": round(sum(hz_vals) / len(hz_vals), 1) if hz_vals else None,
        "distinct_horizons": len(set(hz_vals)),
        "avg_return": round(sum(rp_vals) / len(rp_vals), 4) if rp_vals else None,
        "output_tokens_est": estimate_tokens(text),
    }
    report["ok"] = not errors
    return report


def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters a token for English, fewer for JSON)."""
    return int(len(text or "") / 3.6) + 1


def output_keys(text: str) -> set[str]:
    """Distinct stock keys (ISIN, else ticker@MIC) in a sample output; empty if it doesn't parse."""
    rows, _, _ = parse_output(text)
    out = set()
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if isinstance(r.get("isin"), str) and r["isin"].strip():
            out.add(r["isin"].strip().upper())
        elif isinstance(r.get("ticker"), str):
            out.add(f"{r['ticker'].strip().upper()}@{r.get('mic') or ''}")
    return out


# ----------------------------------------------------------------------------------------------- prompt check
def prompt_checks(text: str) -> list[dict]:
    """Beginner checklist for a prompt. Each item: label, ok, tip. Heuristic keyword checks, not a grade."""
    t = (text or "")
    low = t.lower()
    has = lambda *words: any(w in low for w in words)  # noqa: E731
    count_m = re.search(r"\b(\d{2,3})\s*(?:stocks|equities|companies|names|securities)", low)
    items = [
        ("Within 10,000 characters", 0 < len(t) <= MAX_PROMPT_CHARS,
         f"{len(t):,} of {MAX_PROMPT_CHARS:,} characters used."),
        ("States the market inefficiency and why it exists",
         has("inefficien", "underreact", "overreact", "mispric", "slow to", "neglect", "because"),
         "Say what investors get wrong and why the gap closes. Specific beats broad."),
        ("Sets how many stocks", bool(count_m),
         "Ask for a number, about 50. It also keeps the run inside the token limit."),
        ("Asks for JSON only, no commentary", has("json") and has("only", "no commentary", "no other text",
                                                                  "nothing else", "no prose"),
         "End with: output only the JSON array, no text before or after it."),
        ("Names all seven output keys", all(k in low for k in KEYS),
         "Spell out company_name, ticker, isin, mic, confidence_score, investment_horizon, return_prediction."),
        ("Explains the sign of confidence_score", has("negative", "short") and "confidence" in low,
         "Positive = long, negative = short, 0 = no position, range -1 to 1."),
        ("Ties investment_horizon to a catalyst, under 60 days",
         "horizon" in low and ("60" in low) and has("catalyst", "earnings", "event", "date"),
         "Trading days until the thesis plays out (earnings date, event), always under 60, not one default."),
        ("Return over the same horizon, positive", "return" in low and has("same horizon", "over that horizon",
                                                                           "not annualized", "positive"),
         "return_prediction = expected move over that horizon, not a 12-month number; always positive."),
        ("Asks for correct ISIN and MIC codes", "isin" in low and "mic" in low and has("verify", "correct",
                                                                                     "valid", "check"),
         "Ask the model to verify each 12-character ISIN and the 4-letter MIC of the listing it trades on."),
        ("Asks for the lowest temperature", has("temperature", "reproducib", "deterministic"),
         "BRAIN recommends: use the lowest temperature or equivalent reproducibility setting."),
        ("Asks for dated, primary evidence", has("source", "filing", "dated", "as of", "investor relations"),
         "Ask it to rely on recent filings and official announcements, and to skip names it can't verify."),
        ("Guards against randomness", has("overfit", "random", "robust", "out-of-sample", "persist", "spurious"),
         "Ask it to keep only names where the signal is clear, not borderline cases."),
    ]
    return [{"label": a, "ok": bool(b), "tip": c} for a, b, c in items]


# ----------------------------------------------------------------------------------------------- builder
OUTPUT_SPEC = """OUTPUT FORMAT
Return ONLY a JSON array, with no text, headings or code fences before or after it. One object per stock:
[{"company_name": <str>, "ticker": <str>, "isin": <str>, "mic": <str>, "confidence_score": <float>, \
"investment_horizon": <int>, "return_prediction": <float>}]
- isin: the stock's 12-character ISIN. Verify it; if you cannot confirm it, leave the stock out.
- mic: the 4-letter ISO 10383 code of the exchange where that listing trades (e.g. XNAS, XNYS, XLON, XETR, XTKS).
- confidence_score: from -1 to 1. Positive = long, negative = short, 0 = no position. Size it by conviction.
- investment_horizon: whole number of trading days until the thesis should play out for that stock, tied to a \
concrete catalyst (next earnings date, a scheduled event, or the typical length of comparable moves). Always under \
60. Do not reuse one default number.
- return_prediction: the expected move over that same horizon (not annualized), as a positive decimal (0.04 = 4%). \
Direction comes only from the sign of confidence_score.
Use the lowest temperature or equivalent reproducibility setting. Keep reasoning brief so the whole run stays \
well inside 32,000 tokens."""

TEMPLATE = """ROLE
You are a systematic equity analyst. Build a long/short list of global stocks for the thesis below, using web \
search for current, dated information.

THESIS: {name}
{thesis}

WHY THE INEFFICIENCY EXISTS
{why}

WHERE TO LOOK
{universe}

HOW TO SCORE EACH STOCK
{rules}
Long the stocks that show the effect most clearly; short the ones that show the opposite. Skip borderline cases: \
only keep names where the evidence is clear and recent, so the list reflects the thesis rather than random noise.

EVIDENCE
Rely on dated primary sources: latest filings, quarterly results, guidance and official investor-relations \
announcements. Leave out any stock you cannot verify as currently listed.

SIZE
Return about {count} stocks{balance}.

{output}"""


def build_prompt(name: str, thesis: str, why: str, universe: str, rules: str, count: int = 50,
                 balance: str = "balanced") -> str:
    bal = {"balanced": ", roughly half long and half short",
           "long": ", mostly long", "short": ", mostly short",
           "free": ""}.get(balance, "")
    fill = lambda s, d: (s or "").strip() or d  # noqa: E731
    return TEMPLATE.format(
        name=fill(name, "My thesis"),
        thesis=fill(thesis, "Describe the effect you expect, in one or two sentences."),
        why=fill(why, "Explain which investors get it wrong and why prices adjust slowly."),
        universe=fill(universe, "Global listed equities with enough liquidity to trade."),
        rules=fill(rules, "List the measurable criteria (e.g. revisions, valuation vs peers, momentum)."),
        count=int(count), balance=bal, output=OUTPUT_SPEC,
    )


SYSTEM_TEST = ("Run the user's investment research prompt exactly as written and return only what it asks for. "
               "If the prompt asks for JSON, output the JSON array alone, with no code fences or commentary.")


# ----------------------------------------------------------------------------------------------- saved prompts
def load_prompts(path=None) -> list[dict]:
    return list(store.kv_get(KV_KEY, [], path=path) or [])


def save_prompt(p: dict, path=None) -> dict:
    """Insert or update by id. Returns the stored prompt."""
    prompts = load_prompts(path)
    now = time.strftime("%Y-%m-%d %H:%M")
    p = dict(p)
    if not p.get("id"):
        p["id"] = uuid.uuid4().hex[:10]
        p["created"] = now
        p.setdefault("status", "draft")
    p["updated"] = now
    p["weight"] = round(float(p.get("weight") or 0), 2)
    prompts = [x for x in prompts if x.get("id") != p["id"]] + [p]
    store.kv_set(KV_KEY, prompts, path=path)
    return p


def delete_prompt(pid: str, path=None) -> None:
    store.kv_set(KV_KEY, [x for x in load_prompts(path) if x.get("id") != pid], path=path)


def mark_submitted(pid: str, path=None, today: str | None = None) -> None:
    for p in load_prompts(path):
        if p.get("id") == pid:
            p["status"] = "submitted"
            p["submitted_on"] = today or date.today().isoformat()
            save_prompt(p, path)
            return


def limits(prompts: list[dict], today: str | None = None) -> dict:
    today = today or date.today().isoformat()
    submitted = [p for p in prompts if p.get("status") == "submitted"]
    keys = set()
    for p in submitted:
        keys |= output_keys(p.get("sample_output", ""))
    return {
        "active": sum(1 for p in submitted if float(p.get("weight") or 0) > 0),
        "today": sum(1 for p in submitted if p.get("submitted_on") == today),
        "distinct": len(keys),
        "submitted": len(submitted),
    }


def overlap(prompts: list[dict]) -> tuple[list[str], list[list[int]], int]:
    """Names, pairwise shared-stock counts (diagonal = own count) and distinct stocks across the prompts."""
    names = [p.get("name") or p.get("id", "?") for p in prompts]
    sets = [output_keys(p.get("sample_output", "")) for p in prompts]
    matrix = [[len(a & b) for b in sets] for a in sets]
    union = set().union(*sets) if sets else set()
    return names, matrix, len(union)


def shared_with_others(text: str, prompts: list[dict], exclude_id: str | None = None) -> list[tuple[str, int]]:
    """For a draft's output: how many of its stocks each saved prompt already holds (largest first)."""
    mine = output_keys(text)
    if not mine:
        return []
    out = []
    for p in prompts:
        if p.get("id") == exclude_id:
            continue
        k = len(mine & output_keys(p.get("sample_output", "")))
        if k:
            out.append((p.get("name") or p.get("id"), k))
    return sorted(out, key=lambda x: -x[1])


def copy_fields(p: dict) -> list[tuple[str, str]]:
    """The seven fields in the order of BRAIN's SPC form, ready to copy."""
    return [
        ("1. Prompt Name", p.get("name", "")),
        ("2. Prompt Text", p.get("text", "")),
        ("3. Model", p.get("model", "")),
        ("4. Model Version (optional)", p.get("model_version", "")),
        ("5. Update Frequency", p.get("frequency", "")),
        ("6. Weight", f"{float(p.get('weight') or 0):.2f}"),
        ("7. Sample Output", p.get("sample_output", "")),
    ]
