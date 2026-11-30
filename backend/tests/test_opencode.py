from app.services.opencode import (
    catalog_url,
    extra_headers,
    is_go_base,
    is_opencode_base,
    session_id,
)
from app.services.pricing import default_mode, provider_from_base

GO_BASE = "https://opencode.ai/inference/go/openai/v1"


def test_go_base_headers():
    assert is_opencode_base(GO_BASE)
    assert is_go_base(GO_BASE)
    headers = extra_headers(GO_BASE, "chat-1")
    assert headers["x-opencode-session"] == session_id("chat-1")
    assert headers["x-opencode-session"].startswith("ses_")
    assert catalog_url(GO_BASE).endswith("/inference/go/v1/models")


def test_other_providers_get_no_headers():
    assert extra_headers("https://api.deepseek.com/v1", "chat-1") == {}
    assert extra_headers("", "chat-1") == {}


def test_embedding_headers_skip_session():
    headers = extra_headers(GO_BASE, session=False)
    assert "x-opencode-session" not in headers
    assert "User-Agent" in headers


def test_billing_modes():
    assert provider_from_base(GO_BASE) == "opencode_go"
    assert default_mode("opencode_go") == "monthly"
    assert provider_from_base("https://opencode.ai/inference/openai/v1") == "opencode"
    assert default_mode("opencode") == "payg"
