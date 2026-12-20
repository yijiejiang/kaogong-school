import json
import sqlite3
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def test_resolve_dsh_llm_variants() -> None:
    from app.config import get_settings
    from app.schemas.settings import LlmSettings
    from app.services.dsh_llm import resolve_dsh_llm

    legacy = resolve_dsh_llm(LlmSettings(
        api_base="https://chat.example/v1", api_key="global",
        deepseek_api_base="https://api.deepseek.com", deepseek_api_key="ds-key",
    ))
    assert legacy.provider == "deepseek-official"
    assert legacy.api_base == "https://api.deepseek.com"
    assert legacy.api_key == "ds-key"
    assert legacy.model == get_settings().study_report_dsh_model
    assert legacy.ready and not legacy.opencode

    opencode = resolve_dsh_llm(LlmSettings(
        dsh_api_base="https://opencode.ai/inference/go/openai/v1",
        dsh_api_key="oc_sk_abc", dsh_model="deepseek-v4.1-flash",
    ))
    assert opencode.provider == "opencode-go"
    assert opencode.api_base == "https://opencode.ai/inference/go/openai/v1"
    assert opencode.api_key == "oc_sk_abc"
    assert opencode.model == "deepseek-v4.1-flash"
    assert opencode.ready and opencode.opencode

    variant = resolve_dsh_llm(LlmSettings(
        dsh_api_base="https://opencode.ai/inference/go", dsh_api_key="k",
    ))
    assert variant.provider == "opencode-go"
    assert variant.api_base == "https://opencode.ai/inference/go/openai/v1"

    deepseek_keyless = resolve_dsh_llm(LlmSettings(
        dsh_api_base="https://api.deepseek.com", deepseek_api_key="ds-key",
        dsh_model="deepseek-flash",
    ))
    assert deepseek_keyless.provider == "deepseek-official"
    assert deepseek_keyless.api_key == "ds-key"
    assert deepseek_keyless.ready

    opencode_keyless = resolve_dsh_llm(LlmSettings(
        dsh_api_base="https://opencode.ai/inference/go/openai/v1",
        deepseek_api_key="ds-key",
    ))
    assert opencode_keyless.provider == "opencode-go"
    assert not opencode_keyless.ready

    shared = resolve_dsh_llm(LlmSettings(
        api_base="https://opencode.ai/inference/go/openai/v1",
        api_key="oc_sk_global",
        dsh_api_base="https://opencode.ai/inference/go/openai/v1",
        dsh_model="deepseek-v4.1-flash",
    ))
    assert shared.provider == "opencode-go"
    assert shared.api_key == "oc_sk_global"
    assert shared.ready

    from app.schemas.settings import RoleModelConfig

    role_shared = resolve_dsh_llm(LlmSettings(
        dsh_api_base="https://opencode.ai/inference/go/openai/v1",
        roles={"tutor": RoleModelConfig(
            api_base="https://opencode.ai/inference/go/openai/v1",
            api_key="oc_sk_role",
        )},
    ))
    assert role_shared.api_key == "oc_sk_role"
    assert role_shared.ready

    explicit_wins = resolve_dsh_llm(LlmSettings(
        api_base="https://opencode.ai/inference/go/openai/v1",
        api_key="oc_sk_global",
        dsh_api_base="https://opencode.ai/inference/go/openai/v1",
        dsh_api_key="oc_sk_dsh",
    ))
    assert explicit_wins.api_key == "oc_sk_dsh"

    custom = resolve_dsh_llm(LlmSettings(
        dsh_api_base="https://proxy.example/anthropic", dsh_api_key="k",
    ))
    assert custom.provider == "deepseek-official"
    assert custom.api_base == "https://proxy.example/anthropic"


async def test_dsh_settings_roundtrip() -> None:
    from app.db.session import SessionLocal
    from app.services.settings_service import load_llm_settings, save_llm_settings, to_public

    with TestClient(app):
        pass
    async with SessionLocal() as db:
        previous = await load_llm_settings(db)
        try:
            saved = await save_llm_settings(db, previous.model_copy(update={
                "dsh_api_base": "https://opencode.ai/inference/go/openai/v1",
                "dsh_api_key": "oc_sk_secret",
                "dsh_model": "deepseek-v4.1-flash",
            }))
            assert saved.dsh_api_base == "https://opencode.ai/inference/go/openai/v1"
            assert saved.dsh_api_key == "oc_sk_secret"
            assert saved.dsh_model == "deepseek-v4.1-flash"
            public = to_public(saved)
            assert public.dsh_api_key_set is True
            assert "oc_sk_secret" not in public.dsh_api_key
            assert "••••" in public.dsh_api_key
            assert public.dsh_model == "deepseek-v4.1-flash"

            connection = sqlite3.connect(Path(tempfile.gettempdir()) / "kaogong_pytest.db")
            raw = connection.execute(
                "SELECT value FROM app_settings WHERE key = 'llm'"
            ).fetchone()[0]
            connection.close()
            assert "oc_sk_secret" not in raw

            keep = await save_llm_settings(db, saved.model_copy(update={
                "dsh_api_base": "https://api.deepseek.com",
                "dsh_api_key": "",
                "dsh_model": "deepseek-flash",
            }))
            assert keep.dsh_api_key == "oc_sk_secret"
            assert keep.dsh_api_base == "https://api.deepseek.com"
            assert keep.dsh_model == "deepseek-flash"
        finally:
            await save_llm_settings(db, previous)


def test_dsh_model_list_supports_opencode_catalog(monkeypatch) -> None:
    from app.api import settings as settings_api

    seen = {}

    async def fake_catalog(api_base: str):
        seen["api_base"] = api_base
        return [
            {"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash", "owned_by": "opencode"},
            {"id": "kimi-k3", "name": "Kimi K3", "owned_by": "opencode"},
        ]

    monkeypatch.setattr(settings_api, "fetch_catalog", fake_catalog)
    with TestClient(app) as client:
        response = client.post("/api/settings/models", json={
            "api_base": "https://opencode.ai/inference/go/openai/v1",
            "api_key": "oc_sk_test",
            "kind": "dsh",
        })
    assert response.status_code == 200, response.text
    body = response.json()
    assert seen["api_base"] == "https://opencode.ai/inference/go/openai/v1"
    assert [item["id"] for item in body["models"]] == ["deepseek-v4.1-flash", "kimi-k3"]
    assert body["base_url"].endswith("/inference/go/v1/models")


def test_dsh_test_endpoint_runs_probe_with_opencode_provider(monkeypatch) -> None:
    from app.api import settings as settings_api

    seen = {}

    async def fake_probe(**kwargs):
        seen.update(kwargs)
        return "OK"

    monkeypatch.setattr(settings_api, "run_harness_probe", fake_probe)
    with TestClient(app) as client:
        response = client.post("/api/settings/test", json={
            "kind": "dsh",
            "llm": {
                "dsh_api_base": "https://opencode.ai/inference/go/openai/v1",
                "dsh_api_key": "oc_sk_test",
                "dsh_model": "deepseek-v4.1-flash",
            },
        })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["model"] == "deepseek-v4.1-flash"
    assert body["sample"] == "OK"
    assert seen["provider"] == "opencode-go"
    assert seen["api_base"] == "https://opencode.ai/inference/go/openai/v1"
    assert seen["api_key"] == "oc_sk_test"
    assert seen["model"] == "deepseek-v4.1-flash"


def test_dsh_test_endpoint_reuses_global_opencode_key(monkeypatch) -> None:
    from app.api import settings as settings_api
    from app.schemas.settings import LlmSettings

    opencode_base = "https://opencode.ai/inference/go/openai/v1"
    seen = {}

    async def fake_probe(**kwargs):
        seen.update(kwargs)
        return "OK"

    async def load_shared(_db):
        return LlmSettings(
            api_base=opencode_base,
            api_key="oc_sk_global",
            dsh_api_base=opencode_base,
            dsh_api_key="",
            dsh_model="deepseek-v4.1-flash",
        )

    async def load_missing(_db):
        return LlmSettings(
            api_base=opencode_base,
            api_key="",
            dsh_api_base=opencode_base,
            dsh_api_key="",
            dsh_model="deepseek-v4.1-flash",
        )

    monkeypatch.setattr(settings_api, "run_harness_probe", fake_probe)
    monkeypatch.setattr(settings_api, "load_llm_settings", load_shared)
    payload = {
        "kind": "dsh",
        "llm": {
            "api_base": opencode_base,
            "dsh_api_base": opencode_base,
            "dsh_api_key": "",
            "dsh_model": "deepseek-v4.1-flash",
        },
    }
    with TestClient(app) as client:
        response = client.post("/api/settings/test", json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["ok"] is True
        assert seen["api_key"] == "oc_sk_global"
        assert seen["provider"] == "opencode-go"

        monkeypatch.setattr(settings_api, "load_llm_settings", load_missing)
        missing = client.post("/api/settings/test", json=payload)
        assert missing.status_code == 200
        body = missing.json()
        assert body["ok"] is False
        assert "OpenCode Go" in body["error"]


def test_opencode_patch_builds_pi_ai_provider(monkeypatch) -> None:
    from app.services import deepseek_harness_runner as runner

    monkeypatch.setenv("KAOGONG_DSH_PROVIDER", "opencode-go")
    monkeypatch.setenv("KAOGONG_DSH_OPENCODE_BASE", "https://opencode.ai/inference/go/openai/v1")
    monkeypatch.setenv("KAOGONG_DSH_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("KAOGONG_DSH_OPENCODE_SESSION", "ses_test")
    monkeypatch.setenv("KAOGONG_BACKEND_PYTHON", "python")
    monkeypatch.setenv("KAOGONG_BACKEND_DIR", "/tmp")
    patches = runner._profile_patches(chat=True)
    inserts = [
        entry["insert"][0] for entry in patches
        if isinstance(entry, dict) and isinstance(entry.get("insert"), list)
    ]
    ids = [item["id"] for item in inserts]
    assert "mcp-manager" in ids
    override = next(
        entry for entry in patches
        if isinstance(entry, dict) and entry.get("id") == "llm-pi-ai"
    )
    assert override["name"] == "@deepseek-ai/dsh-llm-pi-ai"
    provider = override["config"]["providers"]["opencode-go"]
    assert provider["api"] == "openai-completions"
    assert provider["baseURL"] == "https://opencode.ai/inference/go/openai/v1"
    assert provider["headers"] == {"x-opencode-session": "ses_test"}
    assert provider["apiKeyEnv"] == "KAOGONG_DSH_OPENCODE_KEY"
    assert provider["models"][0]["id"] == "deepseek-v4.1-flash"
    assert provider["models"][0]["maxTokens"] == 384000
    assert provider["compat"] == {"thinkingFormat": "deepseek"}

    monkeypatch.setenv("KAOGONG_DSH_PROVIDER", "deepseek-official")
    assert runner._opencode_patch() == []
    assert runner._profile_patches(chat=False) == runner.PROFILE_PATCH


def test_dsh_full_profile_keeps_harness_tools_and_persona(monkeypatch) -> None:
    from app.services import deepseek_harness_runner as runner

    monkeypatch.setenv("DSH_SYSTEM_PROMPT", "你是测试人格。")
    monkeypatch.delenv("KAOGONG_DSH_PROVIDER", raising=False)
    patches = runner._profile_patches(chat=True)
    assert runner.CHAT_PROFILE == "sdk"
    assert not any(
        entry.get("id") in {"tool-fs", "tool-bash", "web"}
        and entry.get("disabled")
        for entry in patches
    )
    system_prompt = next(
        entry for entry in patches
        if isinstance(entry, dict) and entry.get("id") == "system-prompt"
    )
    assert system_prompt["config"]["personaPrefix"] == "你是测试人格。"


async def test_dsh_cost_summary_and_billing_source(monkeypatch) -> None:
    from sqlalchemy import delete

    from app.db.models import LlmUsage
    from app.db.session import SessionLocal
    from app.schemas.settings import LlmSettings
    from app.services import settings_service
    from app.services.usage import (
        build_billing_overview,
        build_usage_summary,
        record_harness_usage,
    )

    user = "pytest-dsh-cost"
    opencode_base = "https://opencode.ai/inference/go/openai/v1"
    llm = LlmSettings(
        api_base=opencode_base,
        api_key="oc_sk_global",
        dsh_api_base=opencode_base,
        dsh_model="deepseek-v4.1-flash",
    )
    with TestClient(app):
        pass
    async with SessionLocal() as db:
        await db.execute(delete(LlmUsage).where(LlmUsage.user_id == user))
        await db.commit()
        recorded = await record_harness_usage(
            db,
            user_id=user,
            session_id="s_dsh",
            llm=llm,
            api_base=opencode_base,
            model="deepseek-v4.1-flash",
            usage={
                "input_tokens": 1000,
                "output_tokens": 200,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "total_tokens": 1200,
            },
        )
        assert recorded is True
        await db.commit()
    try:
        async with SessionLocal() as db:
            summary = await build_usage_summary(db, user, days=7)
        role = next(
            item for item in summary["by_role"]
            if item["role"] == "deepseek_harness"
        )
        assert role["role_label"] == "DeepSeek Harness"
        assert role["total_tokens"] == 1200
        assert role["cost"] == 0.0
        provider = next(
            item for item in summary["by_provider"]
            if item["provider"] == "opencode_go"
        )
        assert provider["requests"] == 1
        assert provider["total_tokens"] == 1200
        assert provider["billing_mode"] == "monthly"
        assert any(
            item["role"] == "deepseek_harness" for item in summary["recent"]
        )

        async def fake_load(_db):
            return llm

        monkeypatch.setattr(settings_service, "load_llm_settings", fake_load)
        async with SessionLocal() as db:
            overview = await build_billing_overview(db, user)
        source = next(
            item for item in overview["sources"] if item["service"] == "dsh"
        )
        assert source["provider"] == "opencode_go"
        assert source["model"] == "deepseek-v4.1-flash"
        assert source["base"] == opencode_base
        assert source["billing_mode"] == "monthly"
    finally:
        async with SessionLocal() as db:
            await db.execute(delete(LlmUsage).where(LlmUsage.user_id == user))
            await db.commit()


async def test_run_harness_probe_delegates_provider(monkeypatch) -> None:
    from app.services import deepseek_harness_runner as runner

    captured = {}

    async def fake_run(task, payload, **kwargs):
        captured.update({"task": task, "payload": payload, **kwargs})
        return runner.HarnessReply("OK")

    monkeypatch.setattr(runner, "_run_harness", fake_run)
    text = await runner.run_harness_probe(
        python="py", model="m", api_key="k",
        api_base="https://opencode.ai/inference/go/openai/v1",
        provider="opencode-go",
    )
    assert text == "OK"
    assert captured["task"] == "probe"
    assert captured["provider"] == "opencode-go"
    assert captured["api_base"] == "https://opencode.ai/inference/go/openai/v1"
    assert json.loads(json.dumps(captured["payload"])) == {}
