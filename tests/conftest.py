import pytest


@pytest.fixture(autouse=True)
def disable_external_tracing(monkeypatch):
    for name in ("LANGSMITH_TRACE_MODE", "LANGSMITH_PROJECT", "LANGSMITH_FULL_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
        monkeypatch.setenv(name, "false")
    for name in ("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def isolate_review_settings(monkeypatch):
    for name in (
        "RENDER",
        "RENDER_EXTERNAL_HOSTNAME",
        "ALLOWED_HOSTS",
        "REVIEWS_ENABLED",
        "REVIEW_LIMITS",
        "MAX_CONCURRENT_REVIEWS",
        "REVIEWS_PER_MINUTE",
        "SESSION_REVIEWS_PER_MINUTE",
        "REVIEWS_PER_DAY",
        "UPSTASH_REDIS_REST_URL",
        "UPSTASH_REDIS_REST_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
