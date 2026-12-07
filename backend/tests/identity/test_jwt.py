"""JWT 适配器：签名、算法、字段校验。"""

from datetime import timedelta

import jwt
import pytest

from cicada.identity.adapters.crypto.jwt_issuer import JwtSecretNotLoadedError, JwtTokenIssuer
from cicada.identity.domain.errors import SessionInvalidError
from cicada.identity.domain.model import Session
from tests.fakes import FakeClock
from tests.identity.support import TEST_JWT_SECRET


@pytest.fixture
def issuer(fake_clock: FakeClock) -> JwtTokenIssuer:
    return JwtTokenIssuer(fake_clock, TEST_JWT_SECRET)


def _claims(fake_clock: FakeClock, **overrides: object) -> dict[str, object]:
    now = int(fake_clock.now().timestamp())
    claims: dict[str, object] = {
        "iss": "cicada",
        "sub": "owner",
        "ver": 1,
        "jti": "abc",
        "ep": 0,
        "iat": now,
        "exp": now + 3600,
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def test_round_trip(issuer: JwtTokenIssuer, fake_clock: FakeClock) -> None:
    session = Session.start("jti-1", 7, fake_clock.now())
    decoded = issuer.decode(issuer.issue(session))
    assert decoded == session


def test_tampered_signature_rejected(issuer: JwtTokenIssuer, fake_clock: FakeClock) -> None:
    token = issuer.issue(Session.start("jti", 0, fake_clock.now()))
    header, payload, signature = token.split(".")
    tampered = f"{header}.{payload}.{signature[:-2]}{'AA' if signature[-2:] != 'AA' else 'BB'}"
    with pytest.raises(SessionInvalidError):
        issuer.decode(tampered)


def test_other_secret_rejected(fake_clock: FakeClock) -> None:
    token = jwt.encode(_claims(fake_clock), "x" * 40, algorithm="HS256")
    with pytest.raises(SessionInvalidError):
        JwtTokenIssuer(fake_clock, TEST_JWT_SECRET).decode(token)


def test_alg_none_rejected(issuer: JwtTokenIssuer, fake_clock: FakeClock) -> None:
    token = jwt.encode(_claims(fake_clock), None, algorithm="none")
    with pytest.raises(SessionInvalidError):
        issuer.decode(token)


@pytest.mark.filterwarnings("ignore::jwt.InsecureKeyLengthWarning")
def test_other_algorithm_rejected(issuer: JwtTokenIssuer, fake_clock: FakeClock) -> None:
    token = jwt.encode(_claims(fake_clock), TEST_JWT_SECRET, algorithm="HS512")
    with pytest.raises(SessionInvalidError):
        issuer.decode(token)


@pytest.mark.parametrize(
    "overrides",
    [
        {"ep": None},
        {"ep": "1"},
        {"ep": True},
        {"exp": None},
        {"iat": None},
        {"jti": None},
        {"sub": "someone"},
        {"iss": "evil"},
        {"ver": 2},
    ],
)
def test_bad_claims_rejected(
    issuer: JwtTokenIssuer, fake_clock: FakeClock, overrides: dict[str, object]
) -> None:
    token = jwt.encode(_claims(fake_clock, **overrides), TEST_JWT_SECRET, algorithm="HS256")
    with pytest.raises(SessionInvalidError):
        issuer.decode(token)


def test_issued_in_future_rejected(issuer: JwtTokenIssuer, fake_clock: FakeClock) -> None:
    future = Session.start("jti", 0, fake_clock.now() + timedelta(minutes=5))
    token = issuer.issue(future)
    with pytest.raises(SessionInvalidError):
        issuer.decode(token)
    fake_clock.advance(timedelta(minutes=5))
    assert issuer.decode(token) == future


def test_expiry_is_left_to_session(issuer: JwtTokenIssuer, fake_clock: FakeClock) -> None:
    session = Session.start("jti", 0, fake_clock.now())
    token = issuer.issue(session)
    fake_clock.advance(timedelta(days=31))
    decoded = issuer.decode(token)  # 过期由 Session.is_valid 判断
    assert not decoded.is_valid(fake_clock.now(), 0)


def test_secret_required(fake_clock: FakeClock) -> None:
    issuer = JwtTokenIssuer(fake_clock)
    with pytest.raises(JwtSecretNotLoadedError):
        issuer.issue(Session.start("jti", 0, fake_clock.now()))
    with pytest.raises(ValueError, match="32"):
        issuer.set_secret("too-short")
