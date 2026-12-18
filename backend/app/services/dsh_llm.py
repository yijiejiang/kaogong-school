"""Resolve the LLM endpoint used by DeepSeek Harness.

DSH has its own Base URL / API Key / model in Settings. When the Base URL
points at OpenCode, the DSH worker mounts a pi-ai OpenAI-compatible provider
route (with the required x-opencode-session header). Otherwise it uses the
DeepSeek provider route and accepts Anthropic Messages-compatible endpoints.
"""

from dataclasses import dataclass
from urllib.parse import urlparse

from app.config import get_settings
from app.schemas.settings import LlmSettings
from app.services.deepseek_tools import DEFAULT_BASE
from app.services.deepseek_tools import resolve_config as resolve_deepseek
from app.services.opencode import is_opencode_base, openai_chat_base

DEEPSEEK_PROVIDER = "deepseek-official"
OPENCODE_PROVIDER = "opencode-go"


@dataclass(frozen=True)
class DshLlmConfig:
    provider: str
    model: str
    api_base: str
    api_key: str

    @property
    def ready(self) -> bool:
        return bool(self.api_key.strip())

    @property
    def opencode(self) -> bool:
        return self.provider == OPENCODE_PROVIDER


def _is_deepseek_host(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host == "deepseek.com" or host.endswith(".deepseek.com")


def _shared_opencode_key(llm: LlmSettings | None) -> str:
    """Reuse an OpenCode key configured for global default or a role."""
    if llm is None:
        return ""
    if is_opencode_base(llm.api_base) and llm.api_key.strip():
        return llm.api_key.strip()
    for config in llm.roles.values():
        if is_opencode_base(config.api_base) and config.api_key.strip():
            return config.api_key.strip()
    return ""


def resolve_dsh_llm(llm: LlmSettings | None = None) -> DshLlmConfig:
    settings = get_settings()
    model = (
        ((llm.dsh_model if llm else "") or "").strip()
        or settings.study_report_dsh_model
    )
    base = (llm.dsh_api_base if llm else "").strip()
    key = (llm.dsh_api_key if llm else "").strip()
    if not base:
        deepseek = resolve_deepseek(llm)
        base = deepseek.api_base or DEFAULT_BASE
        if not key:
            key = deepseek.api_key
    elif not key and _is_deepseek_host(base):
        key = resolve_deepseek(llm).api_key
    if is_opencode_base(base):
        if not key:
            key = _shared_opencode_key(llm)
        return DshLlmConfig(
            provider=OPENCODE_PROVIDER,
            model=model,
            api_base=openai_chat_base(base),
            api_key=key,
        )
    return DshLlmConfig(
        provider=DEEPSEEK_PROVIDER,
        model=model,
        api_base=base,
        api_key=key,
    )
