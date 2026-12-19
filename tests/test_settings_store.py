"""Settings store + /api/v1/settings: validation, 0600, key secrecy, CSRF."""

import json
import os
import stat
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import settings_store as st  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    path = str(tmp_path / "settings" / "settings.json")
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", path)
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return path


def test_write_is_atomic_and_0600(isolated):
    st.write({"backend": "agent", "model": "deepseek-chat",
              "base_url": "https://api.deepseek.com/v1", "key": "sk-test-1234567890"})
    mode = stat.S_IMODE(os.stat(isolated).st_mode)
    assert mode == 0o600, oct(mode)
    data = json.load(open(isolated, encoding="utf-8"))
    assert data["version"] == 1
    assert data["agent"]["key"] == "sk-test-1234567890"


def test_public_never_returns_the_key(isolated):
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "sk-test-abcdefgh"})
    pub = st.public()
    assert pub["key_set"] is True and pub["key_hint"] == "…efgh"
    assert "sk-test-abcdefgh" not in json.dumps(pub)


def test_validation_rules():
    for bad in ({"backend": "nope"}, {"model": "bad model!"},
                {"base_url": "ftp://x"}, {"key": "k", "base_url": ""}):
        with pytest.raises(ValueError):
            st.write(bad)


def test_empty_key_clears_and_absent_keeps(isolated):
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "sk-test-abcdefgh"})
    st.write({"model": "deepseek-reasoner"})
    assert st.public()["key_set"] is True
    st.write({"key": ""})
    assert st.public()["key_set"] is False


def test_provider_follows_the_base_url(isolated):
    pub = st.public()
    assert pub["provider"] == "deepseek"                   # nothing set: the default
    assert [p["id"] for p in pub["providers"]][0] == "claude"
    st.write({"base_url": "https://openrouter.ai/api/v1", "key": "sk-or-abcdefgh"})
    assert st.public()["provider"] == "openrouter"
    st.write({"base_url": "http://127.0.0.1:11434/v1", "key": "sk-local-abcdefgh"})
    assert st.public()["provider"] == "ollama"


def test_a_key_never_follows_to_another_provider(isolated):
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "sk-deepseek-abcd"})
    assert st.write({"base_url": "https://api.deepseek.com/beta"})["key_set"] is True
    out = st.write({"provider": "openrouter", "base_url": "https://openrouter.ai/api/v1"})
    assert out["key_set"] is False and out["agent_ready"] is False
    out = st.write({"base_url": "https://api.openai.com/v1", "key": "sk-openai-abcd"})
    assert out["key_set"] is True and out["provider"] == "openai"


def test_settings_win_over_environment(isolated, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://env.example/v1")
    assert st.resolved()[3] == "env"
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "sk-file"})
    base, key, _model, source = st.resolved()
    assert source == "settings" and key == "sk-file"


def test_corrupt_file_is_quarantined(isolated):
    os.makedirs(os.path.dirname(isolated), exist_ok=True)
    with open(isolated, "w", encoding="utf-8") as fh:
        fh.write("{not json")
    assert st.read() == {}
    assert os.path.exists(isolated + ".corrupt")


def test_fab_choice_defaults_to_other_and_round_trips():
    assert st.public()["fab_choice"] == "other"
    assert st.write({"fab_choice": "oshpark"})["fab_choice"] == "oshpark"
    assert st.public()["fab_choice"] == "oshpark"
    st.write({"model": "deepseek-chat"})            # unrelated writes keep it
    assert st.public()["fab_choice"] == "oshpark"
    assert st.write({"fab_choice": "other"})["fab_choice"] == "other"


@pytest.mark.parametrize("bad", ["jlcpcb", "", None, 1, ["oshpark"], "OSHPARK"])
def test_fab_choice_rejects_other_values(bad):
    st.write({"fab_choice": "oshpark"})
    with pytest.raises(ValueError):
        st.write({"fab_choice": bad})
    assert st.public()["fab_choice"] == "oshpark"


def test_fab_quote_url_round_trip_and_independence():
    st.write({"model": "deepseek-chat"})
    out = st.write({"fab_quote_url": "https://jlcpcb.com/quote"})
    assert out["fab_quote_url"] == "https://jlcpcb.com/quote"
    assert st.public()["fab_quote_url"] == "https://jlcpcb.com/quote"
    assert st.public()["model"] == "deepseek-chat"
    st.write({"model": "deepseek-reasoner", "backend": "hermes"})
    assert st.public()["fab_quote_url"] == "https://jlcpcb.com/quote"
    assert st.write({"fab_quote_url": ""})["fab_quote_url"] == ""
    assert st.public()["model"] == "deepseek-reasoner"


@pytest.mark.parametrize("bad", ["file:///etc/passwd", "javascript:alert(1)", "jlcpcb",
                                 "https://a b.example", "https://a.example/\x00",
                                 "https://a.example/\n", "ftp://a.example", 5])
def test_fab_quote_url_rejects_non_http(bad):
    st.write({"fab_quote_url": "https://good.example/q"})
    with pytest.raises(ValueError):
        st.write({"fab_quote_url": bad})
    assert st.public()["fab_quote_url"] == "https://good.example/q"


def test_extra_skill_folders_round_trip_and_independence():
    assert st.public()["extra_skill_folders"] == []
    out = st.write({"extra_skill_folders": ["~/skills", "/opt/team skills"]})
    assert out["extra_skill_folders"] == ["~/skills", "/opt/team skills"]
    assert st.public()["extra_skill_folders"] == ["~/skills", "/opt/team skills"]
    st.write({"model": "deepseek-chat", "fab_quote_url": "https://x.example/q"})
    assert st.public()["extra_skill_folders"] == ["~/skills", "/opt/team skills"]
    st.write({"extra_skill_folders": []})
    assert st.public()["model"] == "deepseek-chat"
    assert st.public()["fab_quote_url"] == "https://x.example/q"
    assert st.public()["extra_skill_folders"] == []


@pytest.mark.parametrize("bad", ["~/skills", None, [1], [["a"]], ["a\nb"], ["a\x00"],
                                 [""], ["x" * 501], ["a"] * 33])
def test_extra_skill_folders_reject_invalid(bad):
    st.write({"extra_skill_folders": ["/keep"]})
    with pytest.raises(ValueError):
        st.write({"extra_skill_folders": bad})
    assert st.public()["extra_skill_folders"] == ["/keep"]


def test_effort_levels_constant():
    assert st.EFFORTS == ("low", "medium", "high")


def test_effort_defaults_to_empty_and_keeps_old_fields(isolated):
    pub = st.public()
    assert pub["effort"] == ""
    assert pub["model"] == "" and pub["harness"] == "native"


@pytest.mark.parametrize("value", ["low", "medium", "high", ""])
def test_effort_roundtrip(isolated, value):
    assert st.write({"effort": value})["effort"] == value
    assert st.public()["effort"] == value


@pytest.mark.parametrize("bad", ["max", "HIGH", 5, None])
def test_bad_effort_is_rejected_and_nothing_changes(isolated, bad):
    st.write({"effort": "low", "model": "m1"})
    before = open(isolated, encoding="utf-8").read()
    with pytest.raises(ValueError):
        st.write({"effort": bad, "model": "m2"})
    assert open(isolated, encoding="utf-8").read() == before


def test_other_writes_keep_effort(isolated):
    st.write({"effort": "high"})
    assert st.write({"model": "deepseek-chat"})["effort"] == "high"


def test_local_presets_are_listed_keyless():
    by_id = {p["id"]: p for p in st.public()["providers"]}
    assert by_id["ollama"]["base_url"] == "http://localhost:11434/v1"
    assert by_id["lmstudio"]["base_url"] == "http://localhost:1234/v1"
    for pid in ("ollama", "lmstudio"):
        assert by_id[pid]["models"] == [] and by_id[pid]["keyless"] is True
    assert not any(by_id[p]["keyless"] for p in ("claude", "deepseek", "openrouter",
                                                  "openai", "custom"))
    ids = [p["id"] for p in st.public()["providers"]]
    assert [i for i in ids if i not in ("ollama", "lmstudio")] == [
        "claude", "codex", "deepseek", "openrouter", "openai", "custom"]


def test_local_provider_is_ready_without_a_key_and_beats_the_environment(isolated, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-env-or")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-openai")
    out = st.write({"provider": "ollama", "base_url": "http://localhost:11434/v1",
                    "model": "qwen2.5-coder"})
    assert out["provider"] == "ollama" and out["key_set"] is False
    assert out["agent_ready"] is True
    base, key, model, source = st.resolved()
    assert (base, model, source) == ("http://localhost:11434/v1", "qwen2.5-coder", "settings")
    assert key == ""


def test_provider_alone_fills_the_preset_url(isolated):
    out = st.write({"provider": "lmstudio"})
    assert out["base_url"] == "http://localhost:1234/v1" and out["agent_ready"] is True


def test_loopback_urls_are_matched_by_host_and_port(isolated):
    for url, pid in (("http://localhost:11434/v1", "ollama"),
                     ("http://127.0.0.1:11434/v1", "ollama"),
                     ("http://localhost:1234/v1", "lmstudio"),
                     ("http://127.0.0.1:1234/v1", "lmstudio"),
                     ("http://localhost:8080/v1", "custom")):
        assert st.write({"base_url": url})["provider"] == pid, url


def test_hosted_providers_still_need_a_key(isolated, monkeypatch):
    for url in ("https://api.deepseek.com/v1", "https://openrouter.ai/api/v1",
                "https://api.openai.com/v1", "https://example.org/v1",
                "http://localhost:8080/v1"):
        out = st.write({"base_url": url, "key": ""})
        assert out["agent_ready"] is False, url


def test_a_hosted_key_does_not_follow_to_a_local_provider(isolated):
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "sk-deepseek-abcd"})
    out = st.write({"provider": "ollama", "base_url": "http://localhost:11434/v1"})
    assert out["key_set"] is False
    assert st.resolved()[1] == ""


def test_chat_to_a_local_provider_needs_no_key_and_sends_none(isolated, monkeypatch):
    import agent_core as ac

    class Resp:
        def read(self):
            return b'{"choices": [{"message": {"role": "assistant", "content": "hi"}}]}'

        def close(self):
            pass

    seen = []
    monkeypatch.setattr(ac, "_urlopen", lambda req, timeout=None: seen.append(req) or Resp())
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "sk-deepseek-abcd"})
    st.write({"provider": "ollama", "base_url": "http://localhost:11434/v1", "model": "m"})
    assert ac.chat_complete([{"role": "user", "content": "x"}], [])["content"] == "hi"
    req = seen[0]
    assert req.full_url == "http://localhost:11434/v1/chat/completions"
    assert "sk-deepseek-abcd" not in str(req.headers)


def test_codex_is_a_harness_and_a_provider(isolated, monkeypatch):
    monkeypatch.setenv("NETLOOM_CODEX_CLI", os.path.join(os.path.dirname(isolated), "nope"))
    assert "codex" in st.HARNESSES
    assert st.write({"harness": "codex"})["harness"] == "codex"
    with pytest.raises(ValueError, match="codex"):
        st.write({"harness": "bogus"})
    st.write({"harness": "native", "base_url": "https://api.deepseek.com/v1",
              "key": "sk-test-1234567890"})
    pub = st.write({"provider": "codex"})
    assert pub["harness"] == "codex" and pub["provider"] == "codex"
    assert pub["key_set"] and pub["base_url"] == "https://api.deepseek.com/v1"
    assert pub["agent_ready"] is False                 # no CLI here, key or not
    by_id = {p["id"]: p for p in pub["providers"]}
    assert by_id["codex"]["base_url"] == "" and by_id["codex"]["keyless"] is False
    pub = st.write({"provider": "deepseek"})
    assert pub["harness"] == "native" and pub["provider"] == "deepseek"
    with pytest.raises(ValueError):
        st.write({"provider": "bogus"})


# ---- web access -------------------------------------------------------------

@pytest.fixture(autouse=True)
def no_search_env(monkeypatch):
    monkeypatch.delenv("NETLOOM_SEARCH_API_KEY", raising=False)


def test_web_defaults_on_an_empty_file():
    assert st.public()["web"] == {
        "enabled": True, "search_provider": "none", "searxng_url": "",
        "key_set": False, "key_hint": "", "key_source": None}


@pytest.mark.parametrize("patch", [
    {"search_provider": "bing"}, {"search_provider": 3}, {"searxng_url": "ftp://x"},
    {"searxng_url": "not a url"}, {"searxng_url": 5}, {"search_key": 5},
    {"search_key": "a\nb"}, {"search_key": "k" * (st.KEY_MAX + 1)},
    {"enabled": "yes"}, {"enabled": 1}])
def test_bad_web_values_are_rejected_and_nothing_changes(patch):
    st.write({"web": {"search_provider": "brave", "search_key": "keep-me-1234"}})
    before = st.read()
    with pytest.raises(ValueError):
        st.write({"model": "other", "web": patch})
    assert st.read() == before
    with pytest.raises(ValueError):
        st.write({"web": "on"})


def test_web_round_trip_and_clearing_the_url():
    out = st.write({"web": {"enabled": False, "search_provider": "searxng",
                            "searxng_url": "http://localhost:8080"}})["web"]
    assert out["enabled"] is False and out["search_provider"] == "searxng"
    assert out["searxng_url"] == "http://localhost:8080"
    assert st.write({"web": {"searxng_url": ""}})["web"]["searxng_url"] == ""


def test_search_key_env_beats_stored_and_is_masked(monkeypatch):
    out = st.write({"web": {"search_key": "stored-key-abcd1234"}})["web"]
    assert (out["key_set"], out["key_hint"], out["key_source"]) == (True, "…1234", "settings")
    assert st.search_key() == ("stored-key-abcd1234", "settings")
    monkeypatch.setenv("NETLOOM_SEARCH_API_KEY", "env-key-zzzz9999")
    assert st.search_key() == ("env-key-zzzz9999", "env")
    shown = json.dumps(st.public())
    assert "env-key-zzzz9999" not in shown and "stored-key-abcd1234" not in shown
    assert st.public()["web"]["key_hint"] == "…9999"


def test_short_search_key_hint_is_set():
    assert st.write({"web": {"search_key": "abc"}})["web"]["key_hint"] == "set"


def test_empty_search_key_clears_only_the_key(monkeypatch):
    st.write({"web": {"enabled": False, "search_provider": "tavily", "search_key": "k12345678"}})
    out = st.write({"web": {"search_key": ""}})["web"]
    assert out["key_set"] is False and out["key_source"] is None
    assert out["enabled"] is False and out["search_provider"] == "tavily"
    st.write({"web": {"search_key": "k12345678"}})
    monkeypatch.setenv("NETLOOM_SEARCH_API_KEY", "envkey-0000")
    assert st.write({"web": {"search_key": ""}})["web"]["key_source"] == "env"


def test_search_key_survives_provider_and_agent_changes():
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "agent-key-1234",
              "web": {"search_key": "k12345678", "search_provider": "brave"}})
    st.write({"web": {"search_provider": "tavily"}})
    st.write({"base_url": "https://api.openai.com/v1"})
    assert st.search_key() == ("k12345678", "settings")

def test_long_thread_tokens_accepts_positive_int():
    assert st.write({"long_thread_tokens": 50000})["long_thread_tokens"] == 50000
    assert st.read()["agent"]["long_thread_tokens"] == 50000
    assert st.public()["long_thread_tokens"] == 50000


def test_long_thread_tokens_unset_is_off():
    assert st.public()["long_thread_tokens"] == "off"


@pytest.mark.parametrize("empty", ["", None])
def test_long_thread_tokens_empty_stores_off(empty):
    st.write({"long_thread_tokens": 100})
    assert st.write({"long_thread_tokens": empty})["long_thread_tokens"] in ("", None)
    assert st.read()["agent"]["long_thread_tokens"] == "off"


@pytest.mark.parametrize("bad", [0, -5, 1.5, 2.0, True, False, "abc", "12", "off"])
def test_long_thread_tokens_rejects_bad_values(bad):
    st.write({"long_thread_tokens": 100})
    before = st.read()
    with pytest.raises(ValueError):
        st.write({"long_thread_tokens": bad})
    assert st.read() == before


def test_cost_budget_defaults_to_zero():
    assert st.agent()["cost_budget"] == 0
    assert st.public()["cost_budget"] == 0


@pytest.mark.parametrize("value", [0, 5, 2.5])
def test_cost_budget_round_trip(value):
    assert st.write({"cost_budget": value})["cost_budget"] == value
    assert st.agent()["cost_budget"] == value
    assert st.write({"model": "deepseek-chat"})["cost_budget"] == value


@pytest.mark.parametrize("bad", [-1, -0.5, True, False, "5", None, float("nan"), float("inf")])
def test_bad_cost_budget_is_rejected_and_keeps_the_value(bad):
    st.write({"cost_budget": 2.5})
    with pytest.raises(ValueError):
        st.write({"cost_budget": bad, "model": "m2"})
    assert st.public()["cost_budget"] == 2.5
    assert st.public()["model"] != "m2"
