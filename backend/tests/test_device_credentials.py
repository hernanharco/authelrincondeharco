"""
Tests para las credenciales de dispositivo (T3a / S10-S11-S12,
odd/tasks/apk-al-corte-r2.md).

Cubre: emisión del secreto (una sola vez, guardado solo como hash), minting
del JWT de dispositivo (`type:"device"`, sin `sid`), uso de ese JWT para
mintir un data token vía el endpoint existente /auth/data-token, el scope
guard que lo rechaza en endpoints normales de usuario, revocación idempotente
por dispositivo, expiración a 90 días y el requisito de hub bearer.

Patrones de fixtures/estilo derivados de tests/test_sessions.py — ese archivo
NO se modifica.
"""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import status
from jose import jwt
from httpx import Response
from sqlalchemy import select

from app.core.config import settings
from app.core.crypto import get_public_key
from app.core.security import get_password_hash
from app.models.device_credential import DeviceCredential
from app.models.tenant import Tenant
from app.models.user import User, UserRole, UserStatus
from app.services.auth.TokenService import TokenService

pytestmark = pytest.mark.asyncio

DEVICES_URL = "/api/v1/auth/devices"
DEVICE_TOKEN_URL = "/api/v1/auth/devices/token"
DATA_TOKEN_URL = "/api/v1/auth/data-token"
SESSIONS_URL = "/api/v1/auth/sessions"
DEVICE_TTL_SECONDS = 7776000  # 90 días (contract T3a)


# ── Helpers ─────────────────────────────────────────────────────

async def _create_user(db_session, *, username: str = "devuser") -> User:
    user = User(
        username=username,
        email=f"{username}@test.com",
        full_name="Device User",
        password_hash=get_password_hash("testpass"),
        role=UserRole.SUPERADMIN,
        status=UserStatus.ACTIVE,
        is_active=True,
        is_locked=False,
        tenant_id=None,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


async def _hub_token(user: User, *, tenant: Tenant | None = None) -> str:
    """Hub JWT con la misma forma que /login o /select-tenant (RS256)."""
    token_service = TokenService()
    data: dict[str, object] = {
        "sub": str(user.id),
        "username": user.username,
        "email": user.email,
        "role": user.role.value,
        "type": "access",
    }
    if tenant is not None:
        data["tenant"] = {"id": tenant.id, "slug": tenant.slug, "name": tenant.name}
    token, _ = await token_service.create_access_token(data)
    return token


def _decode(token: str) -> dict:
    return jwt.decode(
        token,
        get_public_key(),
        algorithms=[settings.algorithm],
        audience=settings.jwt_audience,
    )


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _post_devices(
    client,
    user: User,
    *,
    json: dict | None = None,
    tenant: Tenant | None = None,
    bearer: str | None = None,
) -> Response:
    """POST /auth/devices. `json=None` → petición SIN body."""
    hub = bearer if bearer is not None else await _hub_token(user, tenant=tenant)
    kwargs: dict = {"headers": _auth(hub)}
    if json is not None:
        kwargs["json"] = json
    return await client.post(DEVICES_URL, **kwargs)


async def _issue(
    client,
    user: User,
    *,
    label: str | None = None,
    tenant: Tenant | None = None,
) -> dict:
    """Emite una credencial y devuelve el JSON de la respuesta."""
    body = {} if label is None else {"label": label}
    response = await _post_devices(client, user, json=body, tenant=tenant)
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


async def _mint(client, secret: str) -> Response:
    return await client.post(DEVICE_TOKEN_URL, json={"secret": secret})


# ── Tests ───────────────────────────────────────────────────────

class TestIssueDeviceCredential:
    async def test_issue_returns_secret_once_and_stores_hash(
        self, client, db_session
    ):
        """200 → {id, label, secret, expires_at}; en BD SOLO el hash, 90 d."""
        user = await _create_user(db_session, username="emite")
        data = await _issue(client, user, label="Android")

        assert set(data.keys()) == {"id", "label", "secret", "expires_at"}
        assert uuid.UUID(data["id"])
        assert data["label"] == "Android"
        assert isinstance(data["secret"], str) and len(data["secret"]) >= 32

        # Expiración: 90 días desde la creación (±1 min de tolerancia)
        expires_at = datetime.fromisoformat(data["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        delta = expires_at - datetime.now(timezone.utc)
        assert timedelta(days=89, minutes=59) < delta < timedelta(days=90, minutes=1)

        row = await db_session.get(DeviceCredential, data["id"])
        assert row is not None
        assert row.user_id == user.id
        assert row.label == "Android"
        assert row.revoked_at is None
        assert row.tenant_id is None
        # Nunca el secreto en claro: solo su SHA-256 hex
        assert row.secret_hash == hashlib.sha256(
            data["secret"].encode()
        ).hexdigest()
        assert len(row.secret_hash) == 64
        for column, value in row.__dict__.items():
            if not column.startswith("_"):
                assert data["secret"] not in str(value), column

    async def test_issue_without_body_label_is_null(self, client, db_session):
        """Body ausente → 200 con label null (label es opcional)."""
        user = await _create_user(db_session, username="sinlabel")
        response = await _post_devices(client, user)
        assert response.status_code == status.HTTP_200_OK, response.text
        data = response.json()
        assert data["label"] is None
        assert data["secret"]

    async def test_issue_requires_hub_bearer(self, client):
        """Sin cabecera Authorization → 401."""
        response = await client.post(DEVICES_URL, json={"label": "Android"})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED


class TestDeviceToken:
    async def test_mint_token_contract_and_claims(self, client, db_session):
        """200 → TokenResponse; claims del hub menos `sid`, type="device"."""
        user = await _create_user(db_session, username="mint")
        issued = await _issue(client, user, label="Android")

        response = await _mint(client, issued["secret"])
        assert response.status_code == status.HTTP_200_OK, response.text
        data = response.json()
        assert set(data.keys()) == {"access_token", "token_type", "expires_in"}
        assert data["token_type"] == "bearer"
        assert 0 < data["expires_in"] <= 7200  # TTL corto, como el hub

        claims = _decode(data["access_token"])
        assert claims["sub"] == str(user.id)
        assert claims["type"] == "device"
        assert claims["role"] == user.role.value
        assert claims["username"] == user.username
        assert claims["email"] == user.email
        assert claims["iss"] == settings.jwt_issuer
        assert "jti" in claims and "iat" in claims and "exp" in claims
        assert "sid" not in claims  # sin sesión de navegador que heredar

    async def test_device_token_mints_data_token(self, client, db_session):
        """El JWT de dispositivo sirve de bearer en /auth/data-token (S11)."""
        user = await _create_user(db_session, username="doble")
        issued = await _issue(client, user, label="Android")

        device = await _mint(client, issued["secret"])
        assert device.status_code == status.HTTP_200_OK, device.text
        device_token = device.json()["access_token"]

        response = await client.post(
            DATA_TOKEN_URL, headers=_auth(device_token)
        )
        assert response.status_code == status.HTTP_200_OK, response.text
        claims = _decode(response.json()["access_token"])
        assert claims["sub"] == str(user.id)
        assert claims["type"] == "data"
        assert claims["role"] == "authenticated"
        assert "sid" not in claims

    async def test_tenant_claim_travels_to_data_token(
        self, client, db_session
    ):
        """El tenant del hub queda en la fila, viaja al token de dispositivo
        y de ahí al data token (mismo contrato que el hub del navegador)."""
        tenant = Tenant(id=str(uuid.uuid4()), slug="riderdef", name="Rider")
        db_session.add(tenant)
        await db_session.commit()
        await db_session.refresh(tenant)

        user = await _create_user(db_session, username="tenant")
        issued = await _issue(client, user, tenant=tenant)

        row = await db_session.get(DeviceCredential, issued["id"])
        assert row.tenant_id == tenant.id

        device = await _mint(client, issued["secret"])
        assert device.status_code == status.HTTP_200_OK, device.text
        device_claims = _decode(device.json()["access_token"])
        assert device_claims["tenant"] == {
            "id": tenant.id, "slug": tenant.slug, "name": tenant.name,
        }

        response = await client.post(
            DATA_TOKEN_URL, headers=_auth(device.json()["access_token"])
        )
        assert response.status_code == status.HTTP_200_OK, response.text
        data_claims = _decode(response.json()["access_token"])
        assert data_claims["tenant"]["id"] == tenant.id

    async def test_invalid_secret_401(self, client, db_session):
        """Secreto inventado → 401 (hash no encontrado)."""
        await _create_user(db_session, username="malo")
        response = await _mint(client, "not-a-real-secret")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_revoked_credential_401(self, client, db_session):
        """Credencial revocada → 401 al pedir token."""
        user = await _create_user(db_session, username="revocada")
        issued = await _issue(client, user)
        hub = await _hub_token(user)
        delete = await client.delete(
            f"{DEVICES_URL}/{issued['id']}", headers=_auth(hub)
        )
        assert delete.status_code == status.HTTP_204_NO_CONTENT

        response = await _mint(client, issued["secret"])
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_expired_credential_401(self, client, db_session):
        """expires_at en el pasado → 401 (90 días, S10)."""
        user = await _create_user(db_session, username="vencida")
        issued = await _issue(client, user)
        row = await db_session.get(DeviceCredential, issued["id"])
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db_session.add(row)
        await db_session.commit()

        response = await _mint(client, issued["secret"])
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_inactive_user_401(self, client, db_session):
        """Usuario desactivado → 401 aunque el secreto sea bueno."""
        user = await _create_user(db_session, username="deshabilitado")
        issued = await _issue(client, user)
        user.is_active = False
        db_session.add(user)
        await db_session.commit()

        response = await _mint(client, issued["secret"])
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_secret_not_rotated_on_use(self, client, db_session):
        """El minting NO rota el secreto: dos tenedores no se pueden
        revocar mutuamente (ese es el punto de T3a/S10)."""
        user = await _create_user(db_session, username="dosduenos")
        issued = await _issue(client, user, label="Android")

        first = await _mint(client, issued["secret"])
        second = await _mint(client, issued["secret"])
        assert first.status_code == status.HTTP_200_OK, first.text
        assert second.status_code == status.HTTP_200_OK, second.text
        assert first.json()["access_token"] != second.json()["access_token"]

        # Segunda credencial: la fila y el hash siguen intactos
        result = await db_session.execute(select(DeviceCredential))
        rows = result.scalars().all()
        assert len(rows) == 1
        assert rows[0].secret_hash == hashlib.sha256(
            issued["secret"].encode()
        ).hexdigest()

    async def test_last_seen_at_updated_on_mint(self, client, db_session):
        """Mintear token refresca last_seen_at (best-effort, como el hub)."""
        user = await _create_user(db_session, username="visto")
        issued = await _issue(client, user)
        row = await db_session.get(DeviceCredential, issued["id"])
        row.last_seen_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
        db_session.add(row)
        await db_session.commit()

        response = await _mint(client, issued["secret"])
        assert response.status_code == status.HTTP_200_OK, response.text

        await db_session.refresh(row)
        last_seen = row.last_seen_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        assert last_seen > datetime(2021, 1, 1, tzinfo=timezone.utc)


class TestScopeGuard:
    async def test_device_token_rejected_on_normal_endpoint(
        self, client, db_session
    ):
        """Scope guard: type="device" → 403 en un endpoint normal (S10)."""
        user = await _create_user(db_session, username="guardia")
        issued = await _issue(client, user)
        device = await _mint(client, issued["secret"])
        assert device.status_code == status.HTTP_200_OK
        device_token = device.json()["access_token"]

        response = await client.get(
            SESSIONS_URL, headers=_auth(device_token)
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

    async def test_hub_token_still_accepted_on_normal_endpoint(
        self, client, db_session
    ):
        """El hub normal (type="access") no se ve afectado por el guard."""
        user = await _create_user(db_session, username="normal")
        hub = await _hub_token(user)

        response = await client.get(SESSIONS_URL, headers=_auth(hub))
        assert response.status_code == status.HTTP_200_OK
        assert response.json() == []


class TestRevoke:
    async def test_revoke_idempotent_and_kills_future_tokens(
        self, client, db_session
    ):
        """DELETE → 204, revocada; repetir → 204 (idempotente); el token
        deja de emitirse."""
        user = await _create_user(db_session, username="borrar")
        issued = await _issue(client, user)
        hub = await _hub_token(user)

        first = await client.delete(
            f"{DEVICES_URL}/{issued['id']}", headers=_auth(hub)
        )
        assert first.status_code == status.HTTP_204_NO_CONTENT

        second = await client.delete(
            f"{DEVICES_URL}/{issued['id']}", headers=_auth(hub)
        )
        assert second.status_code == status.HTTP_204_NO_CONTENT

        row = await db_session.get(DeviceCredential, issued["id"])
        assert row.revoked_at is not None

        response = await _mint(client, issued["secret"])
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_revoke_other_users_device_404(
        self, client, db_session
    ):
        """Credencial ajena → 404 (sin filtrar) e intacta."""
        owner = await _create_user(db_session, username="dueno")
        other = await _create_user(db_session, username="invasor")
        issued = await _issue(client, owner)
        hub = await _hub_token(other)

        response = await client.delete(
            f"{DEVICES_URL}/{issued['id']}", headers=_auth(hub)
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

        row = await db_session.get(DeviceCredential, issued["id"])
        assert row.revoked_at is None

        mint = await _mint(client, issued["secret"])
        assert mint.status_code == status.HTTP_200_OK, mint.text

    async def test_revoke_requires_hub_bearer(self, client, db_session):
        user = await _create_user(db_session, username="sinbearer")
        issued = await _issue(client, user)

        response = await client.delete(f"{DEVICES_URL}/{issued['id']}")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
