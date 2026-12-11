import json
import stat
from pathlib import Path

import httpx
import pytest

from engineering_pulse.llm.allowlist import HostNotAllowed
from engineering_pulse.llm.claude_cli import ClaudeToolsError
from engineering_pulse.llm.guard import ProviderPayloadError, RemoteLLMDisabled
from engineering_pulse.llm.ollama import build_model
from engineering_pulse.llm.registry import public_llm_status
from engineering_pulse.llm.stub import StubModel
from engineering_pulse.security.redactor import redact_text
from engineering_pulse.settings import Settings
from engineering_pulse.vectorstore.pgvector_store import identities_conflict

CANARY = "EPCANARY-" + ("a" * 20)
PROMPT = "UNIQUE-PROMPT-NOT-ON-ARGV"
KEY = "sk-ant-" + ("b" * 24)


def _facts() -> dict[str, object]:
    return {
        "note": f"see svc-vault and SEC-7 and ENG-7777 and {CANARY}",
        "commit_count": 1,
        "jira_links": [],
        "allowed_ids": [],
    }


def test_public_status_has_no_secrets() -> None:
    status = public_llm_status(
        Settings(
            llm_provider="anthropic",
            llm_model="claude-sonnet",
            allow_remote_llm=True,
            embed_provider="ollama",
            embed_model="nomic-embed-text",
        )
    )
    assert status == {
        "llm_provider": "anthropic",
        "llm_model": "claude-sonnet",
        "embed_provider": "ollama",
        "embed_model": "nomic-embed-text",
        "remote_llm_enabled": True,
        "remote_full_scopes": [],
    }
    blob = json.dumps(status)
    assert "key" not in blob
    assert "token" not in blob


def test_stub_and_ollama_still_select() -> None:
    stub = build_model("stub", "ignored", "http://127.0.0.1:11434")
    assert isinstance(stub, StubModel)
    ollama = build_model("ollama", "Qwen4-35B-A3B", "http://127.0.0.1:11434")
    assert ollama.provider == "ollama"
    assert ollama.model_name == "Qwen4-35B-A3B"


def test_remote_provider_refuses_without_opt_in() -> None:
    with pytest.raises(RemoteLLMDisabled):
        build_model("anthropic", "claude-sonnet", "https://api.anthropic.com")
    with pytest.raises(RemoteLLMDisabled):
        build_model("openai", "gpt-4.1", "https://api.openai.com")
    with pytest.raises(RemoteLLMDisabled):
        build_model("claude_cli", "claude-sonnet", "")


def test_host_allowlist_blocks_an_unlisted_base_url() -> None:
    with pytest.raises(HostNotAllowed):
        build_model(
            "openai_compatible",
            "local",
            "https://evil.example/v1",
            allow_remote=True,
        )
    with pytest.raises(HostNotAllowed):
        build_model("ollama", "Qwen4-35B-A3B", "http://example.com:11434")


def test_remote_payload_is_redacted_and_audited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PULSE_OPENAI_API_KEY", "sk-" + ("c" * 24))
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        seen["authorization"] = request.headers.get("authorization", "")
        return httpx.Response(200, json={"choices": [{"message": {"content": "{\"summary\":\"ok\"}"}}]})

    audits: list[dict[str, object]] = []
    model = build_model(
        "openai",
        "gpt-test",
        "https://api.openai.com",
        allow_remote=True,
        transport=httpx.MockTransport(handler),
        audit=lambda **kwargs: audits.append(kwargs),
    )
    model.brief({"note": "ordinary change", "commit_count": 1, "jira_links": [], "allowed_ids": []})
    assert "api.openai.com" in seen["url"]
    assert "sk-" not in seen["body"]
    assert audits and audits[0]["detail"]["payload_sha256"]
    assert audits[0]["detail"]["provider"] == "openai"
    assert "sk-" not in json.dumps(audits[0]["detail"])


def test_api_keys_are_redacted() -> None:
    text = f"header {KEY} and AIza{'d' * 24}"
    cleaned = redact_text(text)
    assert KEY not in cleaned
    assert "AIza" not in cleaned
    assert "[REDACTED:anthropic_api_key]" in cleaned
    assert "[REDACTED:gemini_api_key]" in cleaned


def test_embedding_identity_refuses_a_mix() -> None:
    assert identities_conflict([], "nomic-embed-text", 384) is False
    assert identities_conflict([("nomic-embed-text", 384)], "nomic-embed-text", 384) is False
    assert identities_conflict([("nomic-embed-text", 384)], "other", 384) is True
    assert identities_conflict([("nomic-embed-text", 384)], "nomic-embed-text", 768) is True


def _stub_claude(directory: Path, *, help_text: str) -> Path:
    binary = directory / "claude"
    record = directory / "record"
    record.mkdir()
    binary.write_text(
        "\n".join(
            [
                "#!/bin/sh",
                f'record="{record}"',
                'printf "%s\\n" "$@" > "$record/argv"',
                'cat > "$record/stdin"',
                'pwd > "$record/cwd"',
                'ls -A > "$record/listing"',
                'env > "$record/env"',
                'if [ "$1" = "--help" ]; then',
                f'  printf "%s\\n" "{help_text}"',
                "  exit 0",
                "fi",
                "printf '%s\\n' '{\"summary\":\"ok\",\"highlights\":[],\"cited_ids\":[]}'",
                "",
            ]
        ),
        encoding="utf-8",
    )
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    return binary


def test_claude_cli_keeps_the_prompt_off_argv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PULSE_ANTHROPIC_API_KEY", KEY)
    binary = _stub_claude(tmp_path, help_text="--tools --permission-mode --disallowedTools")
    audits: list[dict[str, object]] = []
    model = build_model(
        "claude_cli",
        "claude-sonnet",
        "",
        allow_remote=True,
        claude_bin=str(binary),
        audit=lambda **kwargs: audits.append(kwargs),
    )
    model.brief({"note": PROMPT, "commit_count": 0, "jira_links": [], "allowed_ids": []})
    argv = (tmp_path / "record" / "argv").read_text(encoding="utf-8")
    stdin = (tmp_path / "record" / "stdin").read_text(encoding="utf-8")
    env = (tmp_path / "record" / "env").read_text(encoding="utf-8")
    cwd = (tmp_path / "record" / "cwd").read_text(encoding="utf-8").strip()
    listing = (tmp_path / "record" / "listing").read_text(encoding="utf-8").strip()
    assert PROMPT not in argv
    assert "--tools" in argv
    assert "--permission-mode" in argv
    assert "dontAsk" in argv
    assert "--setting-sources" in argv
    assert "--bare" not in argv
    assert PROMPT in stdin
    assert "PULSE_ANTHROPIC_API_KEY" not in env
    assert "pulse-claude-" in cwd
    assert listing == ""
    assert audits and audits[0]["detail"]["payload_sha256"]


def test_claude_cli_refuses_when_tools_cannot_be_disabled(tmp_path: Path) -> None:
    binary = _stub_claude(tmp_path, help_text="usage: claude")
    with pytest.raises(ClaudeToolsError):
        build_model("claude_cli", "claude-sonnet", "", allow_remote=True, claude_bin=str(binary))


def test_canary_refuses_before_any_send(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PULSE_OPENAI_API_KEY", "sk-" + ("c" * 24))
    sent: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(1)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    model = build_model("openai", "gpt-test", "", allow_remote=True, transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderPayloadError):
        model.brief({"EPCANARY-key": "note", "commit_count": 0, "allowed_ids": []})
    assert sent == []


@pytest.mark.parametrize(
    ("provider", "host"),
    [
        ("anthropic", "api.anthropic.com"),
        ("openai", "api.openai.com"),
        ("gemini", "generativelanguage.googleapis.com"),
    ],
)
def test_cloud_defaults_use_the_official_https_host(monkeypatch: pytest.MonkeyPatch, provider: str, host: str) -> None:
    monkeypatch.setenv("PULSE_ANTHROPIC_API_KEY", "sk-" + ("c" * 24))
    monkeypatch.setenv("PULSE_OPENAI_API_KEY", "sk-" + ("c" * 24))
    monkeypatch.setenv("PULSE_GEMINI_API_KEY", "sk-" + ("c" * 24))
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        if "generateContent" in str(request.url):
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})
        if "/v1/messages" in str(request.url):
            return httpx.Response(200, json={"content": [{"text": "ok"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    model = build_model(provider, "m", "", allow_remote=True, transport=httpx.MockTransport(handler))
    model.brief({"commit_count": 1, "jira_links": [], "allowed_ids": []})
    assert seen["url"].startswith(f"https://{host}")
    assert "11434" not in seen["url"]


def test_claude_cli_counts_as_remote() -> None:
    status = public_llm_status(
        Settings(
            llm_provider="claude_cli",
            llm_model="sonnet",
            allow_remote_llm=True,
            remote_restricted_detail_scopes="svc-vault",
        )
    )
    assert status["remote_llm_enabled"] is True
    assert status["remote_full_scopes"] == ["svc-vault"]
