from unittest.mock import Mock

import httpx
import pytest
from fastapi import HTTPException

from app import __main__, config, limits
from app.limits import ReviewLimits


def test_render_launch(monkeypatch):
    monkeypatch.setattr("sys.argv", ["app"])
    run = Mock()
    monkeypatch.setattr(__main__.uvicorn, "run", run)
    monkeypatch.delenv("PORT", raising=False)
    __main__.main()
    assert run.call_args.kwargs["host"] == "127.0.0.1"
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("PORT", "9876")
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "review.onrender.com")
    monkeypatch.setenv("ALLOWED_HOSTS", "review.example")
    __main__.main()
    run.assert_called_with(
        "app.api:app", host="0.0.0.0", port=9876, workers=1, reload=False
    )
    assert config.trusted_hosts() == ["review.onrender.com", "review.example"]
    monkeypatch.setenv("ALLOWED_HOSTS", "*.example")
    with pytest.raises(ValueError):
        config.trusted_hosts()


def test_hosted_default_and_quota_windows(monkeypatch):
    assert not ReviewLimits(True).enabled
    monkeypatch.setenv("REVIEWS_ENABLED", "true")
    monkeypatch.setenv("SESSION_REVIEWS_PER_MINUTE", "1")
    monkeypatch.setenv("REVIEWS_PER_MINUTE", "2")
    monkeypatch.setenv("REVIEWS_PER_DAY", "3")
    clock = Mock(return_value=20)
    monkeypatch.setattr(limits, "monotonic", clock)
    guard = ReviewLimits(True)
    guard.reserve("one")
    with pytest.raises(HTTPException, match="minute"):
        guard.reserve("one")
    guard.reserve("two")
    with pytest.raises(HTTPException, match="minute"):
        guard.reserve("three")
    clock.return_value = 81
    guard.reserve("one")
    with pytest.raises(HTTPException, match="Daily"):
        guard.reserve("four")


def test_slots_released_after_failure(monkeypatch):
    monkeypatch.setenv("REVIEWS_ENABLED", "true")
    monkeypatch.setenv("MAX_CONCURRENT_REVIEWS", "1")
    guard = ReviewLimits(True)
    with pytest.raises(RuntimeError), guard.admit("one", 3):
        with pytest.raises(HTTPException, match="busy"), guard.admit("two", 3):
            pytest.fail("overlap")
        raise RuntimeError
    with guard.admit("two", 3):
        assert guard.count == 2


def test_persistent_allowance_and_failure(monkeypatch):
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://example.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "fake")
    monkeypatch.setenv("REVIEWS_PER_DAY", "1")

    def reply(count):
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.upstash.io"),
            json=[{"result": count}, {"result": 1}],
        )

    post = Mock(side_effect=[reply(1), reply(2), httpx.ReadTimeout("private")])
    monkeypatch.setattr(httpx, "post", post)
    ReviewLimits(True).reserve("private-session")
    assert "private-session" not in str(post.call_args)
    with pytest.raises(HTTPException, match="Daily"):
        ReviewLimits(True).reserve("new-process")
    with pytest.raises(HTTPException, match="unavailable"):
        ReviewLimits(True).reserve("another-process")
