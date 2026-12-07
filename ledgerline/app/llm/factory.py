from functools import lru_cache

from app.config import settings
from app.llm.base import LLMProvider


@lru_cache(maxsize=1)
def get_provider() -> LLMProvider:
    provider = _base_provider()
    if settings.llm_faults:
        from app.llm.faults import FaultyProvider

        provider = FaultyProvider(provider, settings.llm_faults)
    return provider


def _base_provider() -> LLMProvider:
    if settings.llm_provider == "gemini":
        from app.llm.gemini import GeminiProvider

        return GeminiProvider(api_key=settings.gemini_api_key or "", timeout_s=settings.llm_timeout_seconds)
    if settings.llm_provider == "fake":
        from app.llm.fake import FakeProvider

        return FakeProvider(manifest_path=settings.fake_llm_manifest, delay_seconds=settings.fake_llm_delay_seconds)
    raise RuntimeError(f"Unknown LLM_PROVIDER: {settings.llm_provider!r}")
