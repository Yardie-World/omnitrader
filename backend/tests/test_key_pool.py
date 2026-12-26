"""Rotating API-key pool: enumeration, rotation, cooldowns and env parsing."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.config import get_settings
from app.services import key_pool

BASE = "POLYGON_API_KEY"


@pytest.fixture(autouse=True)
def _isolated_pool(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(key_pool, "_active_env_file", lambda: tmp_path / ".env")
    monkeypatch.setattr(get_settings(), BASE, "primary-key", raising=False)
    monkeypatch.setenv(f"{BASE}_2", "second-key")
    monkeypatch.setenv(f"{BASE}_3", "third-key")
    key_pool.reset()
    yield
    key_pool.reset()


def test_numbered_slots_are_ordered_and_deduplicated(monkeypatch, tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"{BASE}_4=fourth-key\n{BASE}_2=second-key\n", encoding="utf-8")
    monkeypatch.setattr(key_pool, "_active_env_file", lambda: env_file)
    monkeypatch.setenv(f"{BASE}_3", "third-key")

    assert key_pool.pool_index(f"{BASE}_3") == 3
    assert key_pool.pool_base_env(f"{BASE}_3") == BASE
    assert key_pool.env_for_slot(BASE, 1) == BASE
    assert key_pool.env_for_slot(BASE, 4) == f"{BASE}_4"
    assert key_pool.keys_for(BASE) == ["primary-key", "second-key", "third-key", "fourth-key"]


def test_attempt_keys_rotates_and_only_skips_cooling_keys():
    assert key_pool.attempt_keys(BASE) == ["primary-key", "second-key", "third-key"]
    assert key_pool.attempt_keys(BASE) == ["second-key", "third-key", "primary-key"]

    key_pool.note_failure(BASE, "second-key", status_code=429, text="rate limit")
    assert key_pool.attempt_keys(BASE) == ["primary-key", "third-key"]
    assert key_pool.attempt_keys(BASE) == ["third-key", "primary-key"]
    assert key_pool.available_count(BASE) == 2

    key_pool.note_failure(BASE, "primary-key", status_code=401)
    key_pool.note_failure(BASE, "third-key", status_code=429, text="credits were used for the day")
    assert key_pool.attempt_keys(BASE) == []
    assert key_pool.provider_cooldown_remaining(BASE) > 0

    key_pool.clear_cooldowns(BASE)
    assert key_pool.available_count(BASE) == 3


def test_quota_failure_cools_until_utc_midnight():
    delay = key_pool.note_failure(
        BASE,
        "second-key",
        status_code=429,
        text="You have run out of API credits for the day. 908 credits were used.",
    )
    state = key_pool.cooldown_state(BASE, "second-key")
    assert delay > 60
    assert state["cooldown_reason"] == "quota"
    assert state["cooldown_seconds"] > 60
    assert key_pool.cooldown_state(BASE, "primary-key")["cooldown_seconds"] == 0


def test_per_minute_credit_message_is_a_short_rate_limit_not_daily_quota():
    # Twelve Data's real per-minute limit body reuses the words "credits were
    # used"; it must cool the key for ~60s, never until UTC midnight.
    delay = key_pool.note_failure(
        BASE,
        "primary-key",
        status_code=429,
        text=(
            "You have run out of API credits for the current minute. "
            "9 API credits were used, with the current limit being 8. "
            "Wait for the next minute or consider switching to a higher tier plan."
        ),
    )
    state = key_pool.cooldown_state(BASE, "primary-key")
    assert 0 < delay <= 60
    assert state["cooldown_reason"] == "rate_limit"
    assert 0 < state["cooldown_seconds"] <= 60
    assert key_pool.available_count(BASE) == 2


def test_generic_credit_wording_defaults_to_short_rate_limit():
    delay = key_pool.note_failure(
        BASE,
        "primary-key",
        status_code=429,
        text="10 API credits were used.",
    )
    state = key_pool.cooldown_state(BASE, "primary-key")
    assert 0 < delay <= 60
    assert state["cooldown_reason"] == "rate_limit"


def test_clear_cooldowns_only_touches_one_base(monkeypatch):
    other = "TIINGO_TOKEN"
    monkeypatch.setattr(get_settings(), other, "other-primary", raising=False)
    key_pool.note_failure(BASE, "primary-key", status_code=429)
    key_pool.note_failure(other, "other-primary", status_code=429)

    key_pool.clear_cooldowns(BASE)

    assert key_pool.cooldown_state(BASE, "primary-key")["cooldown_seconds"] == 0
    assert key_pool.cooldown_state(other, "other-primary")["cooldown_seconds"] > 0


def test_env_file_primary_and_extras_are_both_readable(monkeypatch, tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(f"{BASE}=file-primary\n{BASE}_2=file-second\n", encoding="utf-8")
    monkeypatch.setattr(key_pool, "_active_env_file", lambda: env_file)
    monkeypatch.setattr(get_settings(), BASE, "file-primary")
    monkeypatch.delenv(f"{BASE}_2", raising=False)
    monkeypatch.delenv(f"{BASE}_3", raising=False)

    assert key_pool.keys_for(BASE) == ["file-primary", "file-second"]
