"""
Tests del login por código (T2 — ODD login-por-codigo, specs S1-S3).

Contrato bajo prueba:
- `POST /api/v1/auth/login-challenge` → `{challenge, expires_in}`; exige
  `code_challenge_method=S256` y valida `redirect_to` contra las mismas
  allowlists del callback de Google, rechazando con error tipado SIN ecoar
  la URL.
- El callback de Google con `challenge=` en el redirect resuelto marca el
  challenge (usuario + token interno) y redirige SIN `token=`; sin
  `challenge` el flujo es idéntico al de siempre (S5).
- `POST /api/v1/auth/login-exchange` → `{access_token, expires_in}` sólo
  para un challenge existente, no vencido, autorizado, con verifier que
  matchea y sin usar (un solo uso).
- Errores tipados: `challenge_unknown`, `challenge_expired`,
  `challenge_not_authorized`, `challenge_used`, `verifier_mismatch`. Los
  tres que delatarían la EXISTENCIA de un challenge ajeno
  (unknown/expired/used) responden con la misma forma: mismo status (401),
  misma estructura `{"detail": "<code>"}` y ningún otro dato.

RED: este archivo se escribió antes que la implementación.
"""
import base64
import hashlib
import json
import re

import pytest
from fastapi import status
from sqlalchemy import select

from app.core.config import settings

pytestmark = pytest.mark.asyncio

SPOKE_CALLBACK = "https://riderdefensa.rincom.es/auth/callback"


# ── Helpers PKCE ────────────────────────────────────────────────────────

def _verifier() -> str:
    """Verifier de la app (nunca viaja al hub): 64 chars base64url."""
    return base64.urlsafe_b64encode(b"x" * 48).rstrip(b"=").decode()


def _s256(verifier: str) -> str:
    """code_challenge = BASE64URL(SHA-256(verifier)), sin padding (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


async def _create_challenge(
    client, redirect_to: str = SPOKE_CALLBACK, method: str = "S256"
) -> dict:
    """POST /login-challenge y devuelve el body (falla el test si no es 200)."""
    verifier = _verifier()
    payload = {
        "code_challenge": _s256(verifier),
        "code_challenge_method": method,
        "redirect_to": redirect_to,
    }
    response = await client.post("/api/v1/auth/login-challenge", json=payload)
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


def _cookie_token(response) -> str:
    """Token httpOnly que el callback setea en la cookie `access_token`."""
    match = re.search(r"access_token=([^;]+)", response.headers.get("set-cookie", ""))
    assert match is not None, f"sin cookie access_token en: {response.headers}"
    return match.group(1)


async def _authorize_via_callback(client, challenge: str, redirect_to: str) -> None:
    """Corre el callback de Google como lo haría el navegador: state con
    el redirect_to del spoke que lleva `challenge=`."""
    state = json.dumps({"redirect_to": f"{redirect_to}?challenge={challenge}"})
    response = await client.get(
        "/api/v1/auth/callback", params={"code": "test_code", "state": state}
    )
    assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT, response.text
    assert response.headers["location"] == f"{redirect_to}?challenge={challenge}"
    assert "token=" not in response.headers["location"]


async def _exchange(client, challenge: str, code_verifier: str) -> dict:
    response = await client.post(
        "/api/v1/auth/login-exchange",
        json={"challenge": challenge, "code_verifier": code_verifier},
    )
    return {"status": response.status_code, "body": response.json()}


# ── Fixtures locales (mismas que test_auth_endpoints, sin tocar conftest) ──

@pytest.fixture
def test_user():
    from app.core.security import get_password_hash
    from app.models.user import User, UserRole, UserStatus

    return User(
        username="testuser",
        email="test@example.com",
        full_name="Test User",
        password_hash=get_password_hash("testpass"),
        role=UserRole.USER,
        status=UserStatus.ACTIVE,
        is_active=True,
        is_locked=False,
    )


@pytest.fixture
def mock_google_exchange(monkeypatch):
    """Mock de GoogleOAuthService.exchange_code (sin red), igual que en
    test_auth_endpoints: se parchea la CLASE con método que recibe self."""
    from app.services.auth.GoogleOAuthService import GoogleOAuthService

    def _install(userinfo: dict):
        async def _exchange(self, code, redirect_uri):
            return userinfo

        monkeypatch.setattr(GoogleOAuthService, "exchange_code", _exchange)

    return _install


# ── POST /login-challenge ──────────────────────────────────────────────

class TestLoginChallenge:
    async def test_create_returns_challenge_and_ttl(self, client):
        """Respuesta exacta: {challenge, expires_in} con el TTL configurado."""
        data = await _create_challenge(client)

        assert set(data.keys()) == {"challenge", "expires_in"}
        assert isinstance(data["challenge"], str) and data["challenge"]
        assert data["expires_in"] == settings.login_challenge_ttl_seconds
        assert data["expires_in"] == 600  # default LOGIN_CHALLENGE_TTL_SECONDS

    async def test_create_stores_only_hashes_and_no_user(self, client, db_session):
        """En BD: hash del challenge id, hash del code_challenge (S256) y
        NADA en claro — ni verifier ni code_challenge. Sin usuario hasta que
        el callback autorice."""
        from app.models.login_challenge import LoginChallenge

        verifier = _verifier()
        code_challenge = _s256(verifier)
        response = await client.post(
            "/api/v1/auth/login-challenge",
            json={
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "redirect_to": SPOKE_CALLBACK,
            },
        )
        assert response.status_code == status.HTTP_200_OK, response.text
        challenge = response.json()["challenge"]

        result = await db_session.execute(select(LoginChallenge))
        rows = result.scalars().all()
        assert len(rows) == 1
        row = rows[0]

        assert row.challenge_hash == hashlib.sha256(
            challenge.encode("utf-8")
        ).hexdigest()
        assert row.code_challenge_hash == hashlib.sha256(
            code_challenge.encode("utf-8")
        ).hexdigest()
        # Ni el verifier ni el code_challenge en claro en ninguna columna
        stored = " ".join(str(v) for v in row.__dict__.values() if v is not None)
        assert verifier not in stored
        assert code_challenge not in stored
        # Sin usuario hasta la autorización (S2)
        assert row.user_id is None
        assert row.token is None
        assert row.authorized_at is None
        assert row.used_at is None
        assert row.redirect_to == SPOKE_CALLBACK

    async def test_create_rejects_redirect_outside_allowlist(self, client):
        """Host no declarado → error tipado 400; la URL jamás se ecoa."""
        response = await client.post(
            "/api/v1/auth/login-challenge",
            json={
                "code_challenge": _s256(_verifier()),
                "code_challenge_method": "S256",
                "redirect_to": "https://evil.example.com/robar",
            },
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json() == {"detail": "redirect_not_allowed"}
        assert "evil" not in response.text
        assert "redirect_to" not in response.text

    async def test_create_rejects_undeclared_app_scheme(self, client):
        """Esquema de app sin declarar en ALLOWED_REDIRECT_APP_URLS → 400."""
        response = await client.post(
            "/api/v1/auth/login-challenge",
            json={
                "code_challenge": _s256(_verifier()),
                "code_challenge_method": "S256",
                "redirect_to": "riderdefensa://auth/callback",
            },
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json() == {"detail": "redirect_not_allowed"}
        assert "riderdefensa" not in response.text

    async def test_create_rejects_unsupported_method(self, client):
        """Sólo S256 (contrato T2): otro método → error tipado."""
        response = await client.post(
            "/api/v1/auth/login-challenge",
            json={
                "code_challenge": _s256(_verifier()),
                "code_challenge_method": "plain",
                "redirect_to": SPOKE_CALLBACK,
            },
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json() == {
            "detail": "unsupported_code_challenge_method"
        }


# ── Flujo completo: challenge → autorizar → canjear ────────────────────

class TestLoginExchangeFlow:
    async def test_full_flow_challenge_authorize_exchange(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Happy path S1+S2: la app pide challenge, el navegador autoriza
        (callback marca el challenge y redirige SIN token) y la app canjea
        challenge + verifier por el MISMO token que el login de Google."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        verifier = _verifier()
        created = await _create_challenge(client)
        challenge = created["challenge"]

        # 2. El navegador autoriza: SIN token= en el Location, sólo challenge=
        state = json.dumps(
            {"redirect_to": f"{SPOKE_CALLBACK}?challenge={challenge}"}
        )
        callback = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )
        assert callback.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = callback.headers["location"]
        assert location == f"{SPOKE_CALLBACK}?challenge={challenge}"
        assert "token=" not in location
        # Todo lo demás del callback sigue igual (S5): la cookie httpOnly.
        token_from_cookie = _cookie_token(callback)

        # 3. La app canjea con el verifier que nunca salió de ella
        result = await _exchange(client, challenge, verifier)
        assert result["status"] == status.HTTP_200_OK, result["body"]
        assert set(result["body"].keys()) == {"access_token", "expires_in"}
        assert result["body"]["access_token"] == token_from_cookie
        assert 0 < result["body"]["expires_in"] <= (
            settings.access_token_expire_minutes * 60
        )

    async def test_callback_with_challenge_never_puts_token_in_location(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Aislante del S1: aunque el redirect_to cruce orígenes, con
        `challenge=` el token no viaja en la URL."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        created = await _create_challenge(client)
        state = json.dumps(
            {"redirect_to": f"{SPOKE_CALLBACK}?challenge={created['challenge']}"}
        )
        response = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        assert "token=" not in response.headers["location"]
        assert f"challenge={created['challenge']}" in response.headers["location"]

    async def test_exchange_unknown_challenge(self, client):
        """Id inexistente → challenge_unknown (401, forma genérica)."""
        result = await _exchange(client, "no-existe-otro-challenge", _verifier())

        assert result["status"] == status.HTTP_401_UNAUTHORIZED
        assert result["body"] == {"detail": "challenge_unknown"}

    async def test_exchange_expired_challenge(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """TTL vencido → challenge_expired (se valida ANTES de autorizado)."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        monkeypatch.setattr(settings, "login_challenge_ttl_seconds", -10)
        created = await _create_challenge(client)
        await _authorize_via_callback(client, created["challenge"], SPOKE_CALLBACK)

        result = await _exchange(client, created["challenge"], _verifier())
        assert result["status"] == status.HTTP_401_UNAUTHORIZED
        assert result["body"] == {"detail": "challenge_expired"}

    async def test_exchange_not_authorized(self, client):
        """Sin pasar por el callback → challenge_not_authorized (S3:
        un challenge sin autorizar no entrega token)."""
        created = await _create_challenge(client)
        verifier = _verifier()

        result = await _exchange(client, created["challenge"], verifier)
        assert result["status"] == status.HTTP_401_UNAUTHORIZED
        assert result["body"] == {"detail": "challenge_not_authorized"}

    async def test_exchange_verifier_mismatch(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Verifier distinto del que originó el challenge → verifier_mismatch."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        created = await _create_challenge(client)
        await _authorize_via_callback(client, created["challenge"], SPOKE_CALLBACK)

        result = await _exchange(
            client, created["challenge"], _verifier() + "otra"
        )
        assert result["status"] == status.HTTP_401_UNAUTHORIZED
        assert result["body"] == {"detail": "verifier_mismatch"}

    async def test_exchange_used_twice(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Un solo uso (S3): el segundo canje con el MISMO verifier
        responde challenge_used."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        verifier = _verifier()
        created = await _create_challenge(client)
        await _authorize_via_callback(client, created["challenge"], SPOKE_CALLBACK)

        first = await _exchange(client, created["challenge"], verifier)
        assert first["status"] == status.HTTP_200_OK, first["body"]

        second = await _exchange(client, created["challenge"], verifier)
        assert second["status"] == status.HTTP_401_UNAUTHORIZED
        assert second["body"] == {"detail": "challenge_used"}

    async def test_verifier_mismatch_consumes_the_challenge(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """S3 (T5): un verifier incorrecto es un intento de adivinanza y quema el
        challenge — el canje correcto posterior ya no puede usarlo."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        verifier = _verifier()
        created = await _create_challenge(client)
        await _authorize_via_callback(client, created["challenge"], SPOKE_CALLBACK)

        bad = await _exchange(client, created["challenge"], "verifier-equivocado")
        assert bad["status"] == status.HTTP_401_UNAUTHORIZED
        assert bad["body"] == {"detail": "verifier_mismatch"}

        good = await _exchange(client, created["challenge"], verifier)
        assert good["status"] == status.HTTP_401_UNAUTHORIZED
        assert good["body"] == {"detail": "challenge_used"}

    async def test_not_authorized_does_not_consume(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """S3 (T5): `not_authorized` NO quema — la app puede despertar antes de
        que el callback del hub marque la autorización, y ese reintento vale."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        verifier = _verifier()
        created = await _create_challenge(client)

        pending = await _exchange(client, created["challenge"], verifier)
        assert pending["status"] == status.HTTP_401_UNAUTHORIZED
        assert pending["body"] == {"detail": "challenge_not_authorized"}

        await _authorize_via_callback(client, created["challenge"], SPOKE_CALLBACK)
        good = await _exchange(client, created["challenge"], verifier)
        assert good["status"] == status.HTTP_200_OK, good["body"]

    async def test_existence_states_share_the_same_response_shape(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Anti-leak: unknown / expired / used responden con EXACTAMENTE la
        misma forma — mismo status (401), misma estructura `{"detail": str}`
        — y el cuerpo no lleva ningún otro dato del challenge."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        # unknown
        unknown = await _exchange(client, "id-que-no-existe", _verifier())

        # expired (autorizado y vencido)
        expired_challenge = await _create_challenge(client)
        await _authorize_via_callback(
            client, expired_challenge["challenge"], SPOKE_CALLBACK
        )
        from datetime import datetime, timedelta, timezone

        from app.models.login_challenge import LoginChallenge

        row = (
            await db_session.execute(
                select(LoginChallenge).where(
                    LoginChallenge.challenge_hash == hashlib.sha256(
                        expired_challenge["challenge"].encode("utf-8")
                    ).hexdigest()
                )
            )
        ).scalar_one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db_session.commit()
        expired = await _exchange(client, expired_challenge["challenge"], _verifier())

        # used
        used_challenge = await _create_challenge(client)
        await _authorize_via_callback(
            client, used_challenge["challenge"], SPOKE_CALLBACK
        )
        verifier = _verifier()
        ok = await _exchange(client, used_challenge["challenge"], verifier)
        assert ok["status"] == status.HTTP_200_OK
        used = await _exchange(client, used_challenge["challenge"], verifier)

        responses = [unknown, expired, used]
        statuses = {r["status"] for r in responses}
        assert statuses == {status.HTTP_401_UNAUTHORIZED}, responses
        for r in responses:
            assert set(r["body"].keys()) == {"detail"}
            assert isinstance(r["body"]["detail"], str)
        # Cada uno con su motivo (contrato T2), pero sin datos extra
        assert unknown["body"]["detail"] == "challenge_unknown"
        assert expired["body"]["detail"] == "challenge_expired"
        assert used["body"]["detail"] == "challenge_used"
