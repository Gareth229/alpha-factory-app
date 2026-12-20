"""In-app AI: one settings form (provider preset, API key, model) and a chat call.

Anthropic goes through the official `anthropic` SDK. Every other provider is called
through its OpenAI-compatible /chat/completions endpoint with plain `requests`.
Keys live in the OS keychain (keyring), never in the database or the repo.
"""
from __future__ import annotations

from dataclasses import dataclass

import requests

from . import store

KEYRING_SERVICE = "alpha-factory-ai"
KV_KEY = "ai_settings"


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    base_url: str          # "" for the native Anthropic client
    key_url: str
    tier: str              # "free" | "paid" | "free+paid"
    note: str
    suggested: tuple[str, ...] = ()
    native: bool = False

    @property
    def free(self) -> bool:
        return self.tier.startswith("free")


# Model lists change monthly, so the form fetches the live list from each provider;
# `suggested` is only the fallback shown when that call fails.
PROVIDERS: dict[str, Provider] = {p.id: p for p in [
    Provider("free", "Free AI (built in, no key)", "https://api.llm7.io/v1", "https://token.llm7.io", "free",
             "Works out of the box with no account: open-weight models (DeepSeek, GLM and others) through the free "
             "LLM7 service, with Pollinations as a backup. Answers are slower and weaker than a keyed provider, "
             "and a free service may log prompts. An optional free LLM7 token raises the rate limit.",
             ("auto",)),
    Provider("anthropic", "Anthropic (Claude API)", "", "https://console.anthropic.com/settings/keys", "paid",
             "Strongest on code, structured alpha expressions and quant reasoning. A claude.ai Pro plan "
             "does not include API access: the API is billed separately.",
             ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"), native=True),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "https://openrouter.ai/keys", "free+paid",
             "One key for many providers' models, including some free ones (model IDs ending in :free).",
             ("anthropic/claude-opus-5-5", "deepseek/deepseek-chat")),
    Provider("gemini", "Google AI Studio (Gemini)", "https://generativelanguage.googleapis.com/v1beta/openai/",
             "https://aistudio.google.com/apikey", "free+paid",
             "Free tier with long-context models. Free-tier prompts may be used to improve Google's products.",
             ("gemini-2.5-flash", "gemini-2.5-pro")),
    Provider("groq", "Groq", "https://api.groq.com/openai/v1", "https://console.groq.com/keys", "free+paid",
             "Very fast inference on open-weight models; good for quick hypothesis iteration.",
             ("llama-3.3-70b-versatile",)),
    Provider("nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1", "https://build.nvidia.com", "free",
             "Free credits for testing a wide range of open-weight coding and reasoning models.",
             ()),
    Provider("mistral", "Mistral (La Plateforme)", "https://api.mistral.ai/v1", "https://console.mistral.ai",
             "free+paid", "Free Experiment plan; on it your requests may be used for training.",
             ("mistral-large-latest",)),
    Provider("deepseek", "DeepSeek", "https://api.deepseek.com", "https://platform.deepseek.com/api_keys", "paid",
             "Low cost for multi-step maths and reasoning models.", ("deepseek-chat", "deepseek-reasoner")),
    Provider("openai", "OpenAI", "https://api.openai.com/v1", "https://platform.openai.com/api-keys", "paid",
             "Strong all-rounder for code and structured JSON output.", ()),
    Provider("custom", "Custom (OpenAI-compatible)", "", "", "paid",
             "Any server with an OpenAI-compatible /chat/completions endpoint, e.g. a local Ollama or LM Studio.",
             ()),
]}

PRIVACY_NOTE = ("Free tiers may log your prompts or use them for training. Don't send proprietary alpha "
                "expressions or your submitted pool to a free tier. The app warns you before it attaches them.")

SYSTEM_PROMPT = """You are a quantitative research assistant inside Streamlit Alpha Factory, a local tool for \
WorldQuant BRAIN consultants. Answer as a sharp quant researcher: conclusion first, plain English, no filler.

You also answer questions about using this app (the attached guide describes every page) and general questions on \
quant finance, coding or anything else the user asks. Keep answers short unless asked for detail.

Rules you must follow:
- You cannot run simulations. Never state or imply a Sharpe, Fitness or correlation for an untested alpha; say "untested".
- Use only data field IDs the user has given you or that appear in the attached context. Never invent field names.
- Use only BRAIN Fast Expression operators you are sure exist. If unsure, say "verify in Operators".
- Consultant D1 gates: Sharpe >= 1.58, Fitness >= 1.0, turnover 1-70%, max weight < 10%, self/prod correlation < 0.7 \
(or Sharpe at least 10% above the correlated alpha), IS ladder, sub-universe test.
- Prefer a new economic mechanism over parameter tweaks; give each alpha a one-sentence rationale.
- Submission is always manual. Never suggest automating it.

When the user asks for alphas to simulate, reply with one JSON object per line (JSONL), no code fence, using keys:
tag, expr, region, universe, delay, decay, truncation, neutralization, mechanism, rationale.
The app can import those lines straight into its queue."""


# ---------------------------------------------------------------------------
# settings + key storage
# ---------------------------------------------------------------------------
def get_settings(path=None) -> dict:
    s = store.kv_get(KV_KEY, {}, path=path) or {}
    pid = s.get("provider") if s.get("provider") in PROVIDERS else "free"   # v3.8: works with no key
    prov = PROVIDERS[pid]
    return {
        "provider": pid,
        "base_url": s.get("base_url") or prov.base_url,
        "model": s.get("model") or (prov.suggested[0] if prov.suggested else ""),
        "effort": s.get("effort") or "medium",
    }


def effective_settings(path=None) -> dict:
    """The settings chat actually uses: a keyed provider whose key isn't saved falls back to the built-in free AI."""
    s = get_settings(path)
    if s["provider"] not in ("free", "custom") and not get_key(s["provider"]):
        p = PROVIDERS["free"]
        return {"provider": "free", "base_url": p.base_url, "model": "auto", "effort": "medium"}
    return s


def save_settings(provider: str, model: str, base_url: str = "", effort: str = "medium", path=None) -> None:
    store.kv_set(KV_KEY, {"provider": provider, "model": model.strip(), "base_url": base_url.strip(),
                          "effort": effort}, path=path)


def _keyring():
    try:
        import keyring
        return keyring
    except Exception:  # noqa: BLE001
        return None


def get_key(provider: str) -> str:
    kr = _keyring()
    try:
        return (kr.get_password(KEYRING_SERVICE, provider) or "") if kr else ""
    except Exception:  # noqa: BLE001
        return ""


def set_key(provider: str, key: str) -> bool:
    kr = _keyring()
    if not kr:
        return False
    try:
        if key:
            kr.set_password(KEYRING_SERVICE, provider, key.strip())
        else:
            try:
                kr.delete_password(KEYRING_SERVICE, provider)
            except Exception:  # noqa: BLE001
                pass
        return True
    except Exception:  # noqa: BLE001
        return False


def mask(key: str) -> str:
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else ("set" if key else "not set")


# ---------------------------------------------------------------------------
# models + chat
# ---------------------------------------------------------------------------
class AIError(RuntimeError):
    pass


def _anthropic_client(key: str):
    try:
        import anthropic
    except ImportError as e:
        raise AIError("The 'anthropic' package isn't installed yet. Restart the app with start.bat so it "
                      "installs the new requirements.") from e
    return anthropic, anthropic.Anthropic(api_key=key, timeout=120.0)


def list_models(provider: str, key: str, base_url: str = "") -> list[str]:
    """Live model IDs from the provider. Raises AIError with a readable reason."""
    prov = PROVIDERS[provider]
    if provider == "free":
        key = key or FREE_ANON_KEY
    if not key:
        raise AIError("Add an API key first.")
    if prov.native:
        anthropic, client = _anthropic_client(key)
        try:
            return [m.id for m in client.models.list(limit=100)]
        except anthropic.AuthenticationError as e:
            raise AIError("Anthropic rejected the key.") from e
        except anthropic.APIError as e:
            raise AIError(f"Anthropic: {e}") from e
    url = (base_url or prov.base_url).rstrip("/") + "/models"
    try:
        r = requests.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=20)
    except requests.RequestException as e:
        raise AIError(f"Couldn't reach {url}: {e}") from e
    if r.status_code in (401, 403):
        raise AIError(f"{prov.name} rejected the key ({r.status_code}).")
    if not r.ok:
        raise AIError(f"{prov.name} returned {r.status_code}: {r.text[:200]}")
    data = r.json().get("data", [])
    return sorted(str(m.get("id")) for m in data if m.get("id"))


KEYLESS = ("free", "custom")
FREE_MODEL_PREFS = ("deepseek-v4-flash", "glm-5.3-flash", "deepseek-v4-pro", "glm-5.2", "gpt-oss-20b",
                    "mistral", "gemma")
FREE_ANON_KEY = "unused"           # LLM7's documented anonymous bearer token
POLLINATIONS_URL = "https://text.pollinations.ai/"
_free_model_cache: dict = {}


def needs_key(provider: str) -> bool:
    return provider not in KEYLESS


def ready(settings: dict | None = None) -> bool:
    """True when the AI can answer: built-in free AI always; other providers once a key and model are saved."""
    s = settings or effective_settings()
    if s["provider"] == "free":
        return True
    return bool(s.get("model")) and (not needs_key(s["provider"]) or bool(get_key(s["provider"])))


def _pick_free_model(base: str, key: str) -> str:
    import time as _t
    hit = _free_model_cache.get(base)
    if hit and _t.time() - hit[1] < 3600:
        return hit[0]
    model = "default"
    try:
        r = requests.get(base.rstrip("/") + "/models", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        ids = [str(m.get("id")) for m in (r.json().get("data") or []) if m.get("id")] if r.ok else []
        for pref in FREE_MODEL_PREFS:
            m = next((i for i in ids if pref in i.lower()), None)
            if m:
                model = m
                break
        else:
            model = ids[0] if ids else model
    except (requests.RequestException, ValueError):
        pass
    _free_model_cache[base] = (model, _t.time())
    return model


def _chat_pollinations(msgs, system) -> str:
    """Backup for the free AI: Pollinations' keyless text endpoint (one prompt in the URL, so context is trimmed)."""
    from urllib.parse import quote
    convo = "\n\n".join(f"{m['role'].upper()}: {m['content']}" for m in msgs[-4:])
    prompt = (system[:3500] + "\n\n" + convo)[-6000:]
    try:
        r = requests.get(POLLINATIONS_URL + quote(prompt, safe=""), timeout=120)
    except requests.RequestException as e:
        raise AIError(f"The free AI services are unreachable right now: {e}") from e
    if not r.ok or not r.text.strip():
        raise AIError(f"The free AI services are busy (Pollinations {r.status_code}). Try again in a minute, "
                      "or add a free Gemini key in AI settings for steadier answers.")
    return r.text.strip()


def _chat_free(msgs, system, s, key) -> str:
    base = s.get("base_url") or PROVIDERS["free"].base_url
    key = key or FREE_ANON_KEY
    model = s.get("model") if s.get("model") not in (None, "", "auto") else _pick_free_model(base, key)
    try:
        return _chat_openai_compatible(msgs, system, {**s, "model": model, "base_url": base}, key, PROVIDERS["free"])
    except AIError as first:
        _free_model_cache.pop(base, None)       # the model slug may have rotated: pick again next time
        try:
            return _chat_pollinations(msgs, system)
        except AIError:
            raise AIError(f"The free AI didn't answer ({first}). Try again in a minute, or add a free Gemini "
                          "key in AI settings for steadier answers.") from first


def chat(messages: list[dict], context: str = "", settings: dict | None = None, key: str | None = None,
         system: str | None = None, temperature: float | None = None) -> str:
    """Send the conversation (list of {"role": "user"|"assistant", "content": str}) and return the reply text.

    `system` replaces the BRAIN research system prompt (the SPC test run sends its own). `temperature` is only
    sent to OpenAI-compatible providers; current Claude models reject sampling settings."""
    s = settings or effective_settings()
    prov = PROVIDERS[s["provider"]]
    key = get_key(prov.id) if key is None else key
    if not key and needs_key(prov.id):
        raise AIError(f"No API key saved for {prov.name}. Add one in AI settings.")
    if not s.get("model") and prov.id != "free":
        raise AIError("Pick a model in AI settings.")
    system = (SYSTEM_PROMPT if system is None else system) + (
        f"\n\n<context>\n{context}\n</context>" if context.strip() else "")
    msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m.get("content")]
    if prov.native:
        return _chat_anthropic(msgs, system, s, key)
    if prov.id == "free":
        return _chat_free(msgs, system, s, key)
    return _chat_openai_compatible(msgs, system, s, key, prov, temperature)


def _chat_anthropic(msgs, system, s, key) -> str:
    anthropic, client = _anthropic_client(key)
    kwargs = dict(model=s["model"], max_tokens=16000, system=system, messages=msgs,
                  output_config={"effort": s.get("effort") or "medium"})
    try:
        if s["model"] in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"):
            # Server-side fallback: if a safety classifier declines, BRAIN-research prompts are re-run
            # on the fallback model inside the same call instead of failing.
            resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                                               **kwargs)
        else:
            resp = client.messages.create(**kwargs)
    except anthropic.AuthenticationError as e:
        raise AIError("Anthropic rejected the key.") from e
    except anthropic.NotFoundError as e:
        raise AIError(f"Model '{s['model']}' not found for this key.") from e
    except anthropic.BadRequestError as e:
        raise AIError(f"Anthropic refused the request: {e.message}") from e
    except anthropic.RateLimitError as e:
        raise AIError("Anthropic rate limit hit. Wait a minute and try again.") from e
    except anthropic.APIConnectionError as e:
        raise AIError("Couldn't reach Anthropic. Check your internet connection.") from e
    except anthropic.APIStatusError as e:
        raise AIError(f"Anthropic error {e.status_code}: {e.message}") from e
    if resp.stop_reason == "refusal":
        return "_The model declined this request._"
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    if resp.stop_reason == "max_tokens":
        text += "\n\n_(cut off at the length limit)_"
    return text


def _chat_openai_compatible(msgs, system, s, key, prov, temperature=None) -> str:
    base = (s.get("base_url") or prov.base_url).rstrip("/")
    if not base:
        raise AIError("Enter the base URL for your custom provider.")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if prov.id == "openrouter":
        headers["X-Title"] = "Streamlit Alpha Factory"
    body = {"model": s["model"], "messages": [{"role": "system", "content": system}] + msgs}
    if temperature is not None:
        body["temperature"] = temperature
    try:
        r = requests.post(f"{base}/chat/completions", json=body, headers=headers, timeout=180)
    except requests.RequestException as e:
        raise AIError(f"Couldn't reach {prov.name}: {e}") from e
    if r.status_code in (401, 403):
        raise AIError(f"{prov.name} rejected the key ({r.status_code}).")
    if r.status_code == 429:
        raise AIError(f"{prov.name} rate limit hit. Free tiers have low limits; wait and retry.")
    if not r.ok:
        raise AIError(f"{prov.name} returned {r.status_code}: {r.text[:300]}")
    try:
        choice = r.json()["choices"][0]
        text = choice["message"].get("content") or ""
    except (KeyError, IndexError, ValueError) as e:
        raise AIError(f"Unexpected reply from {prov.name}: {r.text[:300]}") from e
    if choice.get("finish_reason") == "length":
        text += "\n\n_(cut off at the length limit)_"
    return text


def extract_jsonl(text: str) -> str:
    """Pull JSONL alpha lines (objects with an 'expr' key) out of a reply, ready for the importer."""
    import json
    out = []
    for line in text.replace("```jsonl", "").replace("```json", "").replace("```", "").splitlines():
        line = line.strip().rstrip(",")
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and (obj.get("expr") or obj.get("expression")):
            out.append(json.dumps(obj))
    return "\n".join(out)
