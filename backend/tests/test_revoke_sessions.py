"""
Tests de revoke-sessions (odd/tasks/revoke-sessions.md, T1 + T2):

- S1: `/auth/data-token` revalida la membresía del tenant que trae el hub
  JWT: SUPERADMIN siempre; el resto con fila en `user_tenants`. Sin
  membresía → 403 y NINGÚN data token, aunque el JWT siga vigente y la
  sesión `sid` esté viva.
- S2: `update_user_status` (a cualquier estado ≠ ACTIVE) y
  `update_user_lock` (lock=true) revocan las sesiones activas del usuario
  en la MISMA transacción; reactivar/desbloquear NO resucita nada.
- S3: `remove_member` revoca solo si era el ÚLTIMO tenant (y el usuario no
  es SUPERADMIN); con otras membresías las sesiones quedan intactas.
- S4: `/auth/refresh` rechaza (401) cuentas bloqueadas o con status ≠ ACTIVE.

Patrones de fixtures/estilo derivados de tests/test_sessions.py,
tests/test_data_token.py y tests/test_audit_events.py — esos archivos NO se
modifican. Sin red: httpx.AsyncClient sobre ASGITransport + SQLite.
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest
from fastapi import status
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, get_password_hash
from app.models.audit_event import AuditEvent
from app.models.tenant import Tenant
from app.models.user import User, UserRole, UserStatus
from app.models.user_session import UserSession
from app.models.user_tenant import UserTenant
from app.services.auth.TokenService import TokenService

pytestmark = pytest.mark.asyncio

DATA_TOKEN_URL = "/api/v1/auth/data-token"
SESSIONS_URL = "/api/v1/auth/sessions"
REFRESH_URL = "/api/v1/auth/refresh"
USERS_URL = "/api/v1/users"
TENANTS_URL = "/api/v1/tenants"


# ── Helpers ─────────────────────────────────────────────────────


def auth_headers(user: User) -> dict:
    """Bearer de hub para los endpoints de administración (mismo patrón
    que tests/test_audit_events.py)."""
    return {"Authorization": f"Bearer {create_access_token(subject=str(user.id))}"}


async def seed_tenant(db_session: AsyncSession, slug: str) -> Tenant:
    tenant = Tenant(id=str(uuid.uuid4()), slug=slug, name=f"Tenant {slug}")
    db_session.add(tenant)
    await db_session.commit()
    await db_session.refresh(tenant)
    return tenant


async def seed_user(
    db_session: AsyncSession,
    username: str,
    *,
    role: UserRole = UserRole.USER,
    user_status: UserStatus = UserStatus.ACTIVE,
    is_active: bool = True,
    is_locked: bool = False,
) -> User:
    user = User(
        username=username,
        email=f"{username}@example.com",
        full_name="Revoke Sessions",
        password_hash=get_password_hash("testpass"),
        role=role,
        status=user_status,
        is_active=is_active,
        is_locked=is_locked,
        tenant_id=None,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


async def seed_membership(
    db_session: AsyncSession, user: User, tenant: Tenant, role: str = "USER"
) -> UserTenant:
    membership = UserTenant(
        id=str(uuid.uuid4()),
        user_id=user.id,
        tenant_id=tenant.id,
        role=role,
    )
    db_session.add(membership)
    await db_session.commit()
    await db_session.refresh(membership)
    return membership


async def hub_token(
    user: User, *, sid: Optional[str] = None, tenant: Optional[Tenant] = None
) -> str:
    """Hub JWT con la MISMA forma que /login o /users/select-tenant."""
    token_service = TokenService()
    data: dict = {
        "sub": str(user.id),
        "username": user.username,
        "email": user.email,
        "role": user.role.value,
        "type": "access",
    }
    if sid is not None:
        data["sid"] = sid
    if tenant is not None:
        data["tenant"] = {
            "id": tenant.id,
            "slug": tenant.slug,
            "name": tenant.name,
        }
    token, _ = await token_service.create_access_token(data)
    return token


async def create_session(client: AsyncClient, user: User) -> dict:
    """POST /auth/sessions → {session_id, refresh_token, ...} (sesión viva)."""
    hub = await hub_token(user)
    response = await client.post(
        SESSIONS_URL,
        headers={"Authorization": f"Bearer {hub}", "User-Agent": "RevokeTest/1.0"},
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


async def post_data_token(
    client: AsyncClient,
    user: User,
    *,
    sid: Optional[str] = None,
    tenant: Optional[Tenant] = None,
):
    hub = await hub_token(user, sid=sid, tenant=tenant)
    return await client.post(
        DATA_TOKEN_URL, headers={"Authorization": f"Bearer {hub}"}
    )


async def session_row(db_session: AsyncSession, session_id: str) -> UserSession:
    """Fila de sesión leída SIEMPRE desde la BD: el endpoint escribe desde
    OTRA sesión, así que se refresca la caché de la sesión de test (sin
    expire_all: expiraría también `user` y sus atributos posteriores)."""
    row = await db_session.get(UserSession, session_id)
    assert row is not None, f"sesión {session_id} no existe"
    await db_session.refresh(row)
    return row


async def user_row(db_session: AsyncSession, user_id: int) -> User:
    """Usuario releído desde la BD (misma razón que session_row)."""
    user = await db_session.get(User, user_id)
    assert user is not None, f"usuario {user_id} no existe"
    await db_session.refresh(user)
    return user


async def audit_events(db_session: AsyncSession) -> list[AuditEvent]:
    result = await db_session.execute(select(AuditEvent))
    return list(result.scalars().all())


async def refresh(client: AsyncClient, refresh_token: str):
    return await client.post(REFRESH_URL, json={"refresh_token": refresh_token})


# ── S1: data-token revalida la membresía ────────────────────────


class TestDataTokenMembershipRecheck:
    async def test_member_with_tenant_claim_gets_200(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Miembro del tenant → 200 y el data token hereda el tenant."""
        tenant = await seed_tenant(db_session, "spoke-a")
        user = await seed_user(db_session, "miembro")
        await seed_membership(db_session, user, tenant)
        created = await create_session(client, user)

        response = await post_data_token(
            client, user, sid=created["session_id"], tenant=tenant
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["access_token"]

    async def test_403_after_membership_removed_with_alive_session(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Baja del tenant → 403 con el MISMO JWT y la sesión viva (S1),
        y ningún data token emitido. Le queda OTRO tenant, así que S3 no
        revoca la sesión: aisla la revalidación de la revocación."""
        tenant_a = await seed_tenant(db_session, "spoke-a")
        tenant_b = await seed_tenant(db_session, "spoke-b")
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        user = await seed_user(db_session, "baja")
        await seed_membership(db_session, user, tenant_a)
        await seed_membership(db_session, user, tenant_b)
        created = await create_session(client, user)

        # Sigue miembro → 200
        before = await post_data_token(
            client, user, sid=created["session_id"], tenant=tenant_a
        )
        assert before.status_code == status.HTTP_200_OK, before.text

        # Baja del tenant A (la del B permanece)
        remove = await client.delete(
            f"{TENANTS_URL}/{tenant_a.id}/users/{user.id}",
            headers=auth_headers(admin),
        )
        assert remove.status_code == status.HTTP_200_OK, remove.text

        # Mismo hub JWT (todavía válido) + sesión viva → 403, sin token
        after = await post_data_token(
            client, user, sid=created["session_id"], tenant=tenant_a
        )
        assert after.status_code == status.HTTP_403_FORBIDDEN, after.text
        assert "access_token" not in after.json()
        assert after.json()["detail"] == "No tienes acceso a este tenant"

        # La sesión NO se tocó: le queda el tenant B (S3 no aplica)
        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is None

    async def test_non_member_with_tenant_claim_gets_403(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Triangulación: nunca fue miembro → 403 igualmente."""
        tenant = await seed_tenant(db_session, "spoke-c")
        user = await seed_user(db_session, "intruso")

        response = await post_data_token(client, user, tenant=tenant)

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.text
        assert "access_token" not in response.json()

    async def test_superadmin_without_membership_gets_200(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """SUPERADMIN sin ninguna membresía → 200 (bypass de S1)."""
        tenant = await seed_tenant(db_session, "spoke-sa")
        user = await seed_user(db_session, "root", role=UserRole.SUPERADMIN)
        created = await create_session(client, user)

        response = await post_data_token(
            client, user, sid=created["session_id"], tenant=tenant
        )

        assert response.status_code == status.HTTP_200_OK, response.text

    async def test_non_member_without_tenant_claim_still_gets_200(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Hub SIN claim tenant (login directo) → sin revalidación (A11)."""
        user = await seed_user(db_session, "sinclaim")

        response = await post_data_token(client, user)

        assert response.status_code == status.HTTP_200_OK, response.text


# ── S2: revocación al inactivar / bloquear ──────────────────────


class TestStatusAndLockRevocation:
    async def test_status_change_revokes_active_sessions(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """status ≠ ACTIVE → todas las sesiones activas quedan revocadas,
        con EXACTAMENTE un evento user.status (sin duplicados)."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        user = await seed_user(db_session, "inactivar")
        s1 = await create_session(client, user)
        s2 = await create_session(client, user)

        response = await client.patch(
            f"{USERS_URL}/{user.id}/status",
            json={"status": "INACTIVE"},
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        for created in (s1, s2):
            row = await session_row(db_session, created["session_id"])
            assert row.revoked_at is not None

        # is_active sigue derivado del status (coherencia de campos)
        target = await user_row(db_session, user.id)
        assert target.status == UserStatus.INACTIVE
        assert target.is_active is False

        events = await audit_events(db_session)
        assert len(events) == 1
        assert events[0].action == "user.status"
        assert events[0].details["to"] == "INACTIVE"

    async def test_reactivating_does_not_revive_sessions(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Volver a ACTIVE NO resucita las sesiones revocadas: hay que
        loguearse de nuevo (el sid viejo cae en el chequeo del data token)."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        user = await seed_user(db_session, "reaprobado")
        created = await create_session(client, user)

        suspend = await client.patch(
            f"{USERS_URL}/{user.id}/status",
            json={"status": "SUSPENDED"},
            headers=auth_headers(admin),
        )
        assert suspend.status_code == status.HTTP_200_OK, suspend.text

        activate = await client.patch(
            f"{USERS_URL}/{user.id}/status",
            json={"status": "ACTIVE"},
            headers=auth_headers(admin),
        )
        assert activate.status_code == status.HTTP_200_OK, activate.text

        target = await user_row(db_session, user.id)
        assert target.status == UserStatus.ACTIVE
        assert target.is_active is True

        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is not None  # sigue revocada

        # El hub viejo (sid revocado) ya no acuña data tokens
        denied = await post_data_token(client, user, sid=created["session_id"])
        assert denied.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_setting_active_on_active_user_keeps_sessions(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Triangulación: ACTIVE → ACTIVE no toca sesiones (no hay baja)."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        user = await seed_user(db_session, "yaactivo")
        created = await create_session(client, user)

        response = await client.patch(
            f"{USERS_URL}/{user.id}/status",
            json={"status": "ACTIVE"},
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is None

    async def test_lock_revokes_and_unlock_does_not_revive(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """lock=true revoca; lock=false NO resucita. Un evento por acción
        (user.lock / user.unlock), sin duplicados."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        user = await seed_user(db_session, "bloqueado")
        s1 = await create_session(client, user)
        s2 = await create_session(client, user)

        lock = await client.patch(
            f"{USERS_URL}/{user.id}/lock",
            json={"is_locked": True},
            headers=auth_headers(admin),
        )
        assert lock.status_code == status.HTTP_200_OK, lock.text
        for created in (s1, s2):
            row = await session_row(db_session, created["session_id"])
            assert row.revoked_at is not None

        unlock = await client.patch(
            f"{USERS_URL}/{user.id}/lock",
            json={"is_locked": False},
            headers=auth_headers(admin),
        )
        assert unlock.status_code == status.HTTP_200_OK, unlock.text
        for created in (s1, s2):
            row = await session_row(db_session, created["session_id"])
            assert row.revoked_at is not None  # intactas: no se resucita

        events = await audit_events(db_session)
        assert len(events) == 2
        assert {event.action for event in events} == {"user.lock", "user.unlock"}

    async def test_expired_session_is_not_marked_revoked(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Solo `expires_at > now()`: la sesión ya caducada no se marca
        (su vigencia ya la resuelve el propio chequeo de expiración)."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        user = await seed_user(db_session, "caducada")
        live = await create_session(client, user)
        stale = await create_session(client, user)

        row = await session_row(db_session, stale["session_id"])
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db_session.add(row)
        await db_session.commit()

        response = await client.patch(
            f"{USERS_URL}/{user.id}/lock",
            json={"is_locked": True},
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        live_row = await session_row(db_session, live["session_id"])
        stale_row = await session_row(db_session, stale["session_id"])
        assert live_row.revoked_at is not None
        assert stale_row.revoked_at is None

    async def test_revoked_session_blocks_refresh(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Sesión revocada por el servicio → el refresh cae (401)."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        user = await seed_user(db_session, "cortado")
        created = await create_session(client, user)

        response = await client.patch(
            f"{USERS_URL}/{user.id}/status",
            json={"status": "INACTIVE"},
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        denied = await refresh(client, created["refresh_token"])
        assert denied.status_code == status.HTTP_401_UNAUTHORIZED


# ── S3: quitar del último tenant ────────────────────────────────


class TestRemoveMemberRevocation:
    async def test_remove_last_membership_revokes_sessions(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Último tenant (y no SUPERADMIN) → todas las sesiones activas
        revocadas, con EXACTAMENTE un evento membership.remove y la misma
        respuesta snapshot de siempre."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        tenant = await seed_tenant(db_session, "unico")
        user = await seed_user(db_session, "solo-unico")
        membership = await seed_membership(db_session, user, tenant)
        created = await create_session(client, user)

        response = await client.delete(
            f"{TENANTS_URL}/{tenant.id}/users/{user.id}",
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK, response.text
        snapshot = response.json()
        assert snapshot["id"] == membership.id
        assert snapshot["user_id"] == str(user.id)
        assert snapshot["tenant_id"] == tenant.id
        assert snapshot["role"] == "USER"

        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is not None

        events = await audit_events(db_session)
        assert len(events) == 1
        assert events[0].action == "membership.remove"

    async def test_remove_one_of_two_memberships_keeps_sessions(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Quedan otros tenants → las sesiones NO se revocan (la sesión es
        del hub, multi-tenant; el acceso lo corta S1)."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        tenant_a = await seed_tenant(db_session, "spoke-a")
        tenant_b = await seed_tenant(db_session, "spoke-b")
        user = await seed_user(db_session, "multitenant")
        await seed_membership(db_session, user, tenant_a)
        await seed_membership(db_session, user, tenant_b)
        created = await create_session(client, user)

        response = await client.delete(
            f"{TENANTS_URL}/{tenant_a.id}/users/{user.id}",
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is None

    async def test_remove_last_membership_of_superadmin_keeps_sessions(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """S3: el bypass de SUPERADMIN también aplica a la revocación."""
        admin = await seed_user(db_session, "admin", role=UserRole.ADMIN)
        tenant = await seed_tenant(db_session, "spoke-sa")
        user = await seed_user(db_session, "root", role=UserRole.SUPERADMIN)
        await seed_membership(db_session, user, tenant)
        created = await create_session(client, user)

        response = await client.delete(
            f"{TENANTS_URL}/{tenant.id}/users/{user.id}",
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK, response.text

        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is None

        # Y sigue pudiendo acuñar data tokens con ese tenant (S1 bypass)
        minted = await post_data_token(client, user, tenant=tenant)
        assert minted.status_code == status.HTTP_200_OK, minted.text


# ── S4: /auth/refresh endurecido ────────────────────────────────


class TestRefreshHardening:
    async def test_refresh_rejected_when_account_is_locked(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Cuenta bloqueada → 401 aunque el refresh y la sesión sigan
        vivos (bloqueo directo en BD: sin pasar por el servicio, para
        aislar el chequeo de S4 de la revocación de S2)."""
        user = await seed_user(db_session, "bloqueada")
        created = await create_session(client, user)

        user.is_locked = True
        db_session.add(user)
        await db_session.commit()

        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is None  # la sesión sigue viva

        response = await refresh(client, created["refresh_token"])
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_refresh_rejected_when_status_is_not_active(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """status ≠ ACTIVE → 401. is_active queda True a propósito: el
        chequeo nuevo es por `status`, no solo por la bandera."""
        user = await seed_user(db_session, "suspendida")
        created = await create_session(client, user)

        user.status = UserStatus.SUSPENDED
        user.is_active = True
        db_session.add(user)
        await db_session.commit()

        row = await session_row(db_session, created["session_id"])
        assert row.revoked_at is None  # la sesión sigue viva

        response = await refresh(client, created["refresh_token"])
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_refresh_works_for_healthy_user(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Control positivo: cuenta ACTIVE, desbloqueada y activa → 200."""
        user = await seed_user(db_session, "sana")
        created = await create_session(client, user)

        response = await refresh(client, created["refresh_token"])
        assert response.status_code == status.HTTP_200_OK, response.text
