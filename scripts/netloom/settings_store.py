"""Install-wide viewer settings: ~/.netloom/settings.json (0600).

Holds the agent backend ("agent" | "hermes"), the model provider, the model,
the base URL and the API key, plus the web access options (on/off, search
provider, search key, SearXNG URL; NETLOOM_SEARCH_API_KEY overrides the stored
search key). Keys never leaves this process except as a
4-character hint.

A provider is a preset (base URL + suggested models) for an OpenAI-compatible
endpoint, or "claude": the Claude subscription of whoever runs the viewer,
reached through Claude Code (`agent_claude`) — no key is stored for it.
"codex" is the same idea with the Codex CLI (`agent_codex`).

The Mouser parts-search key (patch field "mouser_key") is write-only too;
MOUSER_API_KEY overrides it.

Precedence for the LLM: this file first (the user set it in the UI), then
OPENROUTER_API_KEY, then OPENAI_API_KEY + OPENAI_BASE_URL. `resolved()`
reports which source won, so a scripted run is never silently overridden.

NETLOOM_SETTINGS_PATH overrides the file (tests, alternate profiles).
"""

import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re
import threading
import urllib.parse

BACKENDS = ("agent", "hermes")
HARNESSES = ("native", "deepagents", "claude", "codex")
CLI_HARNESSES = ("claude", "codex")   # a CLI with its own login: no key, no base URL
QUESTIONS = ("ask", "auto")        # agent.ask: wait for the user | take the recommendation
EFFORTS = ("low", "medium", "high")
REASONING_PROVIDERS = ("openai", "openrouter")   # the ones that take reasoning_effort
# Claude Code wraps a run up at this share of the usage limit (percent), or, when
# the CLI reports none, at this many tokens per run (0 = no budget)
LIMIT_THRESHOLD_DEFAULT = 90
TOKEN_BUDGET_DEFAULT = 2_000_000
COST_BUDGET_DEFAULT = 0   # USD per run; 0 = no limit
DEFAULT_BASE = "https://api.deepseek.com/v1"
# id, label, base URL (None = typed by the user / none needed), suggested models
PROVIDERS = (
    ("claude", "Claude (your subscription, no key)", None,
     ("fable", "opus", "sonnet", "haiku")),
    ("codex", "Codex (your own Codex login, no key)", None, ()),
    ("deepseek", "DeepSeek", "https://api.deepseek.com/v1",
     ("deepseek-chat", "deepseek-reasoner")),
    ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1",
     ("anthropic/claude-sonnet-4.5", "openai/gpt-4o-mini", "deepseek/deepseek-chat")),
    ("openai", "OpenAI", "https://api.openai.com/v1", ("gpt-4o-mini", "gpt-4o")),
    ("ollama", "Ollama (local, no key)", "http://localhost:11434/v1", ()),
    ("lmstudio", "LM Studio (local, no key)", "http://localhost:1234/v1", ()),
    ("custom", "Other OpenAI-compatible endpoint", None, ()),
)
PROVIDER_IDS = tuple(p[0] for p in PROVIDERS)
KEYLESS = ("ollama", "lmstudio")             # local servers: complete without a key
LOOPBACK = ("localhost", "127.0.0.1", "::1")
DEFAULT_MODEL = "deepseek-chat"
MODEL_RE = re.compile(r"[A-Za-z0-9._:/-]{0,64}")
URL_RE = re.compile(r"https?://[^\s]{1,190}")
QUOTE_URL_RE = re.compile(r"https?://[^\s\x00-\x1f\x7f]{1,1990}")
KEY_MAX = 200
FAB_CHOICES = ("oshpark", "other")    # which fab house the quote hand-off targets
SEARCH_PROVIDERS = ("none", "brave", "tavily", "searxng")
# quick-place keys of the schematic editor: one key -> a library symbol
# (and an optional value). Case matters: "d" is D, "D" is Shift+D. Plain c
# opens the agent chat, so the capacitor sits on Shift+C.
QUICK_PLACE_DEFAULT = (
    {"key": "r", "lib_id": "Device:R", "value": ""},
    {"key": "C", "lib_id": "Device:C", "value": ""},
    {"key": "L", "lib_id": "Device:L", "value": ""},
    {"key": "d", "lib_id": "Device:D", "value": ""},
    {"key": "D", "lib_id": "Device:LED", "value": ""},
    {"key": "n", "lib_id": "power:GND", "value": ""},
    {"key": "v", "lib_id": "power:+3V3", "value": ""},
)
# keys the schematic editor and the app already use (tools, chat, fit, views)
QUICK_PLACE_RESERVED = frozenset("wlaghqptTbeixy" "cfF12345")
QUICK_PLACE_MAX = 24
LIB_ID_RE = re.compile(r"[^\s:\"\\/]{1,64}:[^\s:\"\\/]{1,96}")
SKILL_FOLDERS_MAX = 32
SKILL_FOLDER_LEN = 500
LOCK = threading.Lock()


class QuoteUrlError(ValueError):
    """A fab house quote URL that is not an http(s) URL (served as 400)."""


def path():
    return (os.environ.get("NETLOOM_SETTINGS_PATH")
            or os.path.join(os.path.expanduser("~"), ".netloom", "settings.json"))


def _quarantine(broken):
    try:
        os.replace(path(), path() + ".corrupt")
    except OSError:
        pass


def read():
    """The raw dict; {} when unset, unreadable or corrupt (quarantined)."""
    try:
        with open(path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        _quarantine(path())
        return {}
    return data if isinstance(data, dict) else {}


def agent():
    a = read().get("agent")
    a = dict(a) if isinstance(a, dict) else {}
    a.setdefault("limit_threshold", LIMIT_THRESHOLD_DEFAULT)
    a.setdefault("token_budget", TOKEN_BUDGET_DEFAULT)
    a.setdefault("cost_budget", COST_BUDGET_DEFAULT)
    return a


def questions():
    q = agent().get("questions")
    return q if q in QUESTIONS else "ask"


def resolved():
    """(base_url, key, model, source) or None when nothing is configured."""
    a = agent()
    key = str(a.get("key") or "").strip()
    local = _preset_id(str(a.get("base_url") or ""), KEYLESS)
    if local and a.get("harness") not in CLI_HARNESSES:   # no key, and a hosted one never goes here
        return (str(a["base_url"]).strip(), "",
                str(a.get("model") or "").strip() or DEFAULT_MODEL, "settings")
    if key:
        return (str(a.get("base_url") or "").strip(), key,
                str(a.get("model") or "").strip() or DEFAULT_MODEL, "settings")
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if key:
        return (os.environ.get("OPENROUTER_BASE_URL",
                               "https://openrouter.ai/api/v1").rstrip("/"),
                key, os.environ.get("NETLOOM_AGENT_MODEL", "openai/gpt-4o-mini"), "env")
    key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if key:
        return (os.environ.get("OPENAI_BASE_URL",
                               "https://api.openai.com/v1").rstrip("/"),
                key, os.environ.get("NETLOOM_AGENT_MODEL", "gpt-4o-mini"), "env")
    return None


def web():
    """The web access options with defaults (stored under the agent section)."""
    w = agent().get("web")
    w = w if isinstance(w, dict) else {}
    return {"enabled": w.get("enabled") is not False,
            "search_provider": (w.get("search_provider")
                                if w.get("search_provider") in SEARCH_PROVIDERS else "none"),
            "searxng_url": str(w.get("searxng_url") or ""),
            "search_key": str(w.get("search_key") or "").strip()}


def search_key():
    """(key, source): NETLOOM_SEARCH_API_KEY wins over the stored key; ("", None) if none."""
    key = (os.environ.get("NETLOOM_SEARCH_API_KEY") or "").strip()
    if key:
        return key, "env"
    key = web()["search_key"]
    return (key, "settings") if key else ("", None)


def public_web():
    """The web options as served: the search key only as a hint."""
    w = web()
    key, source = search_key()
    return {"enabled": w["enabled"], "search_provider": w["search_provider"],
            "searxng_url": w["searxng_url"], "key_set": bool(key),
            "key_hint": ("…" + key[-4:]) if len(key) >= 8 else ("" if not key else "set"),
            "key_source": source}


def mouser_key():
    """(key, source): MOUSER_API_KEY wins over the saved key; ("", None) if none."""
    key = (os.environ.get("MOUSER_API_KEY") or "").strip()
    if key:
        return key, "env"
    key = str((read().get("mouser") or {}).get("key") or "").strip()
    return (key, "settings") if key else ("", None)


def public_mouser():
    """The Mouser key as served: only a hint, never the key."""
    key, source = mouser_key()
    return {"key_set": bool(key),
            "key_hint": ("…" + key[-4:]) if len(key) >= 8 else ("" if not key else "set"),
            "key_source": source}


def _host(url):
    return (urllib.parse.urlsplit(url or "").hostname or "").lower()


def _port(url):
    try:
        return urllib.parse.urlsplit(url or "").port
    except ValueError:
        return None


def _preset_id(base, only=None):
    """The preset id whose host matches `base`; a local server by host and port."""
    host = _host(base)
    for pid, _label, preset, _models in PROVIDERS:
        if not preset or (only is not None and pid not in only):
            continue
        if pid in KEYLESS:
            if (host in LOOPBACK and _host(preset) in LOOPBACK
                    and _port(base) == _port(preset)):
                return pid
        elif _host(preset) == host:
            return pid
    return None


def provider(a=None):
    """The provider id: "claude" / "codex" with that harness, else by base URL."""
    a = agent() if a is None else a
    if a.get("harness") in CLI_HARNESSES:
        return a["harness"]
    base = str(a.get("base_url") or "")
    if not base:
        cfg = resolved()
        base = cfg[0] if cfg and cfg[3] == "env" else base
    if not base:
        return "deepseek"                    # the documented default
    return _preset_id(base) or "custom"


def public():
    """Response shape: never the key itself."""
    a = agent()
    key = str(a.get("key") or "")
    cfg = resolved()
    harness = a.get("harness") if a.get("harness") in HARNESSES else "native"
    ready = bool(cfg and cfg[0])
    if harness == "claude":                   # Claude Code brings its own login
        import agent_claude
        ready = agent_claude.available()
    elif harness == "codex":                  # so does Codex; signed out is not ready
        import agent_codex
        ready = agent_codex.available() and agent_codex.login()["logged_in"] is not False
    return {"backend": a.get("backend") if a.get("backend") in BACKENDS else "agent",
            "provider": provider(a),
            "providers": [{"id": pid, "label": label, "base_url": base or "",
                           "models": list(models),
                           "keyless": pid in KEYLESS}
                          for pid, label, base, models in PROVIDERS],
            "harness": harness,
            "questions": questions(),
            "claude_model": str(a.get("claude_model") or ""),
            "limit_threshold": a["limit_threshold"],
            "token_budget": a["token_budget"],
            "cost_budget": a["cost_budget"],
            "long_thread_tokens": _long_thread_public(a.get("long_thread_tokens")),
            "model": str(a.get("model") or ""),
            "effort": a.get("effort") if a.get("effort") in EFFORTS else "",
            "base_url": str(a.get("base_url") or ""),
            "fab_quote_url": str(read().get("fab_quote_url") or ""),
            "fab_choice": fab_choice(),
            "web": public_web(),
            "mouser": public_mouser(),
            "extra_skill_folders": extra_skill_folders(),
            "key_set": bool(key),
            "key_hint": ("…" + key[-4:]) if len(key) >= 8 else ("" if not key else "set"),
            "source": cfg[3] if cfg else None,
            "agent_ready": ready,
            "quick_place": quick_place(),
            "quick_place_reserved": "".join(sorted(QUICK_PLACE_RESERVED)),
            "models": ["deepseek-chat", "deepseek-reasoner"]}


def fab_choice():
    """"oshpark" or "other" (the default, also for a damaged entry)."""
    value = read().get("fab_choice")
    return value if value in FAB_CHOICES else "other"


def _long_thread_public(value):
    """Unset reads as "off"; an explicit off (stored "off") as null."""
    if value is None:
        return "off"
    return None if value == "off" else value


def clean_quick_place(rows):
    """Validated quick-place rows (key, lib_id, value). Raises ValueError."""
    if not isinstance(rows, list) or len(rows) > QUICK_PLACE_MAX:
        raise ValueError("quick_place must be a list of at most %d rows" % QUICK_PLACE_MAX)
    out, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("a quick-place row must be an object")
        key, lib_id, value = row.get("key"), row.get("lib_id"), row.get("value", "")
        if not isinstance(key, str) or len(key) != 1 or not key.isalnum() or not key.isascii():
            raise ValueError("a quick-place key is one letter or digit")
        if key in QUICK_PLACE_RESERVED:
            raise ValueError("key %s is already used by the editor" % key)
        if key in seen:
            raise ValueError("key %s is used twice" % key)
        if not isinstance(lib_id, str) or not LIB_ID_RE.fullmatch(lib_id):
            raise ValueError("lib_id must look like Library:Symbol (key %s)" % key)
        if not isinstance(value, str) or len(value) > 64 or any(ord(c) < 32 for c in value):
            raise ValueError("value must be printable and under 64 chars (key %s)" % key)
        seen.add(key)
        out.append({"key": key, "lib_id": lib_id, "value": value.strip()})
    return out


def quick_place():
    """The saved quick-place keys, or the defaults (also for a damaged entry)."""
    rows = read().get("quick_place")
    if rows is None:
        return [dict(r) for r in QUICK_PLACE_DEFAULT]
    try:
        return clean_quick_place(rows)
    except ValueError:
        return [dict(r) for r in QUICK_PLACE_DEFAULT]


def clean_extra_skill_folders(value):
    """Validated list of extra skill folders (paths as typed). Raises ValueError."""
    if not isinstance(value, list) or len(value) > SKILL_FOLDERS_MAX:
        raise ValueError("extra_skill_folders must be a list of at most %d folders" % SKILL_FOLDERS_MAX)
    out = []
    for item in value:
        if (not isinstance(item, str) or not item.strip() or len(item) > SKILL_FOLDER_LEN
                or any(ord(c) < 32 or ord(c) == 127 for c in item)):
            raise ValueError("a skill folder is a printable path of under %d chars"
                             % SKILL_FOLDER_LEN)
        out.append(item.strip())
    return out


def extra_skill_folders():
    """The saved extra skill folders; [] when unset or damaged."""
    try:
        return clean_extra_skill_folders(read().get("extra_skill_folders", []))
    except ValueError:
        return []


def _clean_key(value):
    if not isinstance(value, str):
        raise ValueError("key must be a string")
    if len(value) > KEY_MAX or any(ord(c) < 32 for c in value):
        raise ValueError("key must be printable and under %d chars" % KEY_MAX)
    return value.strip()


def _clean_quote_url(value):
    if not isinstance(value, str):
        raise QuoteUrlError("fab_quote_url must be a string")
    if not value:
        return ""
    if not QUOTE_URL_RE.fullmatch(value) or not urllib.parse.urlsplit(value).hostname:
        raise QuoteUrlError("fab_quote_url must be an http(s) URL without spaces")
    return value


def _merge_web(stored, patch):
    """The stored web options with a validated patch applied. Raises ValueError."""
    if not isinstance(patch, dict):
        raise ValueError("web must be an object")
    w = dict(stored) if isinstance(stored, dict) else {}
    if "enabled" in patch:
        if not isinstance(patch["enabled"], bool):
            raise ValueError("web.enabled must be true or false")
        w["enabled"] = patch["enabled"]
    if "search_provider" in patch:
        if patch["search_provider"] not in SEARCH_PROVIDERS:
            raise ValueError("search_provider must be one of: %s" % ", ".join(SEARCH_PROVIDERS))
        w["search_provider"] = patch["search_provider"]
    if "searxng_url" in patch:
        raw = patch["searxng_url"]
        if not isinstance(raw, str) or (raw and not URL_RE.fullmatch(raw)):
            raise ValueError("searxng_url must be an http(s) URL")
        w["searxng_url"] = raw.rstrip("/")
    if "search_key" in patch:
        w["search_key"] = _clean_key(patch["search_key"])
    return w


def write(patch):
    """Validated merge; returns the new public shape. Raises ValueError."""
    if not isinstance(patch, dict):
        raise ValueError("body must be an object")
    quote = _clean_quote_url(patch["fab_quote_url"]) if "fab_quote_url" in patch else None
    if "fab_choice" in patch and patch["fab_choice"] not in FAB_CHOICES:
        raise ValueError("fab_choice must be oshpark or other")
    folders = clean_extra_skill_folders(patch["extra_skill_folders"]) if "extra_skill_folders" in patch else None
    cur = read()
    a = dict(cur.get("agent") or {})
    old_host = _host(a.get("base_url"))
    if "backend" in patch:
        if patch["backend"] not in BACKENDS:
            raise ValueError("backend must be agent or hermes")
        a["backend"] = patch["backend"]
    if "harness" in patch:
        if patch["harness"] not in HARNESSES:
            raise ValueError("harness must be native, deepagents, claude or codex")
        a["harness"] = patch["harness"]
    if "questions" in patch:
        if patch["questions"] not in QUESTIONS:
            raise ValueError("questions must be ask or auto")
        a["questions"] = patch["questions"]
    if "claude_model" in patch:
        if (not isinstance(patch["claude_model"], str)
                or not MODEL_RE.fullmatch(patch["claude_model"])):
            raise ValueError("claude_model: letters, digits and . _ : / - only (max 64)")
        a["claude_model"] = patch["claude_model"]
    if "limit_threshold" in patch:
        value = patch["limit_threshold"]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not 1 <= value <= 100):
            raise ValueError("limit_threshold must be a percentage from 1 to 100")
        a["limit_threshold"] = value
    if "token_budget" in patch:
        value = patch["token_budget"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("token_budget must be a whole number of tokens (0 = none)")
        a["token_budget"] = value
    if "cost_budget" in patch:
        value = patch["cost_budget"]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or value != value or value < 0 or value == float("inf")):
            raise ValueError("cost_budget must be an amount in US dollars (0 = none)")
        a["cost_budget"] = value
    if "long_thread_tokens" in patch:
        value = patch["long_thread_tokens"]
        if value is None or value == "":
            a["long_thread_tokens"] = "off"
        elif isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError("long_thread_tokens must be a positive whole number of tokens, or empty (off)")
        else:
            a["long_thread_tokens"] = value
    if "model" in patch:
        if not isinstance(patch["model"], str) or not MODEL_RE.fullmatch(patch["model"]):
            raise ValueError("model: letters, digits and . _ : / - only (max 64)")
        a["model"] = patch["model"]
    if "effort" in patch:
        if not isinstance(patch["effort"], str) or patch["effort"] not in ("",) + EFFORTS:
            raise ValueError("effort must be one of: %s, or empty" % ", ".join(EFFORTS))
        a["effort"] = patch["effort"]
    if "base_url" in patch:
        raw = patch["base_url"]
        if raw and (not isinstance(raw, str) or not URL_RE.fullmatch(raw)):
            raise ValueError("base_url must be an http(s) URL")
        a["base_url"] = (raw or "").rstrip("/")
    if patch.get("provider") in KEYLESS and "base_url" not in patch:
        a["base_url"] = next(p[2] for p in PROVIDERS if p[0] == patch["provider"])
    if "key" in patch:
        a["key"] = _clean_key(patch["key"])
    elif a.get("key") and old_host and _host(a.get("base_url")) != old_host:
        a["key"] = ""                        # never send one provider's key to another
    if "provider" in patch:                  # last: the provider decides the harness
        if patch["provider"] not in PROVIDER_IDS:
            raise ValueError("provider must be one of: %s" % ", ".join(PROVIDER_IDS))
        if patch["provider"] in CLI_HARNESSES:
            a["harness"] = patch["provider"]
        elif a.get("harness") in CLI_HARNESSES:
            a["harness"] = "native"
    if a.get("key") and not (a.get("base_url") or "").strip():
        raise ValueError("a key needs a base_url (e.g. https://api.deepseek.com/v1)")
    if "web" in patch:
        a["web"] = _merge_web(a.get("web"), patch["web"])
    if "mouser_key" in patch:
        cur["mouser"] = dict(cur.get("mouser") if isinstance(cur.get("mouser"), dict) else {},
                             key=_clean_key(patch["mouser_key"]))
    if "fab_quote_url" in patch:
        cur["fab_quote_url"] = quote
    if "fab_choice" in patch:
        cur["fab_choice"] = patch["fab_choice"]
    if folders is not None:
        cur["extra_skill_folders"] = folders
    if "quick_place" in patch:
        if patch["quick_place"] is None:
            cur.pop("quick_place", None)     # back to the defaults
        else:
            cur["quick_place"] = clean_quick_place(patch["quick_place"])
    cur["version"] = 1
    cur["agent"] = a
    dest = path()
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    tmp = dest + ".tmp-%d" % os.getpid()
    with LOCK:
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(cur, fh, indent=1, ensure_ascii=False)
            os.replace(tmp, dest)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        os.chmod(dest, 0o600)
    return public()
