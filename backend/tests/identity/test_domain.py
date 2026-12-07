"""领域规则：密码规则、限流判定、会话有效期与续期、凭据变更。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.identity.domain.errors import PasswordNotSetError, WeakPasswordError
from cicada.identity.domain.model import (
    RENEW_AFTER,
    SESSION_TTL,
    Credential,
    PasswordPolicy,
    Session,
)
from cicada.identity.domain.throttle import AttemptStats, ThrottlePolicy

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("password", "ok"),
    [
        ("abcdefghijk", False),  # 11 位
        ("abcdefghijkl", True),  # 12 位
        ("a" * 4 + "bcd" + "x" * 249, True),  # 256 位
        ("abcd" * 64 + "e", False),  # 257 位
        ("aaaaaaaaaaaa", False),
        ("ababababababab", False),  # 只有 2 种字符
        (" " * 12, False),
    ],
)
def test_password_policy(password: str, ok: bool) -> None:
    if ok:
        PasswordPolicy.check(password)
    else:
        with pytest.raises(WeakPasswordError):
            PasswordPolicy.check(password)


def test_throttle_allows_below_minute_limit() -> None:
    stats = AttemptStats(ip_failures_1m=4, ip_oldest_failure_1m=NOW, ip_failures_1h=4)
    assert ThrottlePolicy.decide(stats, NOW).allowed


def test_throttle_rejects_five_failures_in_a_minute() -> None:
    oldest = NOW - timedelta(seconds=20)
    stats = AttemptStats(
        ip_failures_1m=5, ip_oldest_failure_1m=oldest, ip_failures_1h=5, ip_last_failure_at=NOW
    )
    decision = ThrottlePolicy.decide(stats, NOW)
    assert not decision.allowed
    assert decision.retry_after_seconds == 40


def test_throttle_locks_fifteen_minutes_after_twenty_failures() -> None:
    last = NOW - timedelta(minutes=5)
    stats = AttemptStats(ip_failures_1h=20, ip_last_failure_at=last)
    decision = ThrottlePolicy.decide(stats, NOW)
    assert not decision.allowed
    assert decision.retry_after_seconds == 600
    later = ThrottlePolicy.decide(stats, last + timedelta(minutes=15, seconds=1))
    assert later.allowed


def test_throttle_takes_longest_wait() -> None:
    stats = AttemptStats(
        ip_failures_1m=5,
        ip_oldest_failure_1m=NOW - timedelta(seconds=30),
        ip_failures_1h=25,
        ip_last_failure_at=NOW,
    )
    assert ThrottlePolicy.decide(stats, NOW).retry_after_seconds == 15 * 60


def test_throttle_global_failures_only_slow_down() -> None:
    decision = ThrottlePolicy.decide(AttemptStats(global_failures_1h=100), NOW)
    assert decision.allowed
    assert decision.slow_down
    assert not ThrottlePolicy.decide(AttemptStats(global_failures_1h=99), NOW).slow_down


def test_session_validity() -> None:
    session = Session.start("jti", 3, NOW)
    assert session.expires_at == NOW + SESSION_TTL
    assert session.is_valid(NOW, 3)
    assert not session.is_valid(NOW, 4)
    assert not session.is_valid(NOW + SESSION_TTL, 3)
    assert session.is_valid(NOW + SESSION_TTL - timedelta(seconds=1), 3)


def test_session_renewal_boundary() -> None:
    session = Session.start("jti", 0, NOW)
    assert not session.needs_renewal(NOW + RENEW_AFTER - timedelta(seconds=1))
    assert session.needs_renewal(NOW + RENEW_AFTER)


def test_credential_changes() -> None:
    credential = Credential(password_hash=None, session_epoch=0)
    with pytest.raises(PasswordNotSetError):
        credential.require_password()
    rotated = credential.rotated("h1")
    assert rotated == Credential("h1", 1)
    assert rotated.with_hash("h2") == Credential("h2", 1)
    assert rotated.revoked_all() == Credential("h1", 2)
    assert rotated.require_password() == "h1"
