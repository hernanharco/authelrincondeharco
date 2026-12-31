"""
Tests del endpoint de lectura de auditoría T2 (S3) — GET /api/v1/audit/events.

Contrato que protegen:
- Permisos: 401 sin token, 403 para un usuario no admin (USER); solo ADMIN+.
- Orden: created_at DESC con desempate id DESC.
- Filtros: tenant_id, user_id (objetivo), action, from/to (ISO sobre
  created_at, INCLUSIVOS), individuales y combinados; `total` cuenta TODAS
  las filas que cumplen, no solo la página.
- Paginación: limit (default 50, máx 200) / offset (>= 0). limit > 200 se
  RECHAZA con 422 (decisión documentada: no se recorta en silencio).
- Forma: { items: [...], total } con las 12 columnas de AuditEventOut.

Sin red: httpx.AsyncClient sobre ASGITransport + SQLite (aiosqlite),
mismo patrón que tests/test_audit_events.py.
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest
from fastapi import status
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.audit_event import AuditEvent
from app.models.user import User, UserRole, UserStatus

pytestmark = pytest.mark.asyncio

ENDPOINT = "/api/v1/audit/events"
T0 = datetime(2026, 1, 1, 12, 0, 0)

EVENT_KEYS = {
    "id",
    "created_at",
    "actor_user_id",
    "actor_email",
    "actor_role",
    "action",
    "target_user_id",
    "target_user_email",
    "target_tenant_id",
    "target_tenant_slug",
    "details",
    "ip",
}


# ── Helpers (mismo patrón que test_audit_events) ──────────────────


def auth_headers(user: User) -> dict:
    token = create_access_token(subject=str(user.id))
    return {"Authorization": f"Bearer {token}"}


async def seed_user(db_session: AsyncSession, **overrides) -> User:
    defaults = dict(
        username=f"user{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        full_name="Audit Reader",
        password_hash="$2b$12$hashed_password",
        role=UserRole.USER,
        status=UserStatus.ACTIVE,
        is_active=True,
        is_locked=False,
    )
    defaults.update(overrides)
    user = User(**defaults)
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


async def seed_admin(db_session: AsyncSession) -> User:
    return await seed_user(
        db_session,
        username="admin",
        email="admin@example.com",
        role=UserRole.ADMIN,
    )


async def seed_event(
    db_session: AsyncSession, *, created_at: datetime, **overrides
) -> AuditEvent:
    """Inserta un evento directamente (control total de created_at / id)."""
    defaults = dict(
        id=str(uuid.uuid4()),
        created_at=created_at,
        actor_user_id=None,
        actor_email="admin@example.com",
        actor_role="ADMIN",
        action="user.status",
        target_user_id=None,
        target_user_email=None,
        target_tenant_id=None,
        target_tenant_slug=None,
        details={"from": "ACTIVE", "to": "SUSPENDED"},
        ip="203.0.113.7",
    )
    defaults.update(overrides)
    event = AuditEvent(**defaults)
    db_session.add(event)
    await db_session.commit()
    await db_session.refresh(event)
    return event


# ── Permisos (S3: solo admin) ─────────────────────────────────────


class TestAuditEventsPermissions:
    async def test_missing_token_returns_401(self, client: AsyncClient):
        """Sin Authorization → 401 (oauth2_scheme)."""
        response = await client.get(ENDPOINT)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_non_admin_user_returns_403(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Rol USER → 403 (get_current_admin_user)."""
        plain = await seed_user(db_session)
        response = await client.get(ENDPOINT, headers=auth_headers(plain))
        assert response.status_code == status.HTTP_403_FORBIDDEN

    async def test_admin_can_list_events(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """ADMIN → 200 con la página y el total."""
        admin = await seed_admin(db_session)
        await seed_event(db_session, created_at=T0)
        await seed_event(db_session, created_at=T0 + timedelta(hours=1))

        response = await client.get(ENDPOINT, headers=auth_headers(admin))

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert set(body) == {"items", "total"}
        assert len(body["items"]) == 2
        assert body["total"] == 2


# ── Orden (created_at desc, desempate id desc) ────────────────────


class TestAuditEventsOrdering:
    async def test_orders_created_at_desc_with_id_tiebreak(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Más reciente primero; con created_at igual, id DESC desempata."""
        admin = await seed_admin(db_session)
        old = await seed_event(
            db_session,
            created_at=T0,
            id="00000000-0000-4000-8000-000000000001",
        )
        tie_low = await seed_event(
            db_session,
            created_at=T0 + timedelta(hours=1),
            id="00000000-0000-4000-8000-000000000000",
        )
        tie_high = await seed_event(
            db_session,
            created_at=T0 + timedelta(hours=1),
            id="00000000-0000-4000-8000-000000000002",
        )

        response = await client.get(ENDPOINT, headers=auth_headers(admin))

        assert response.status_code == status.HTTP_200_OK
        ids = [item["id"] for item in response.json()["items"]]
        assert ids == [tie_high.id, tie_low.id, old.id]


# ── Filtros (individuales y combinados) ───────────────────────────


class TestAuditEventsFilters:
    async def test_filter_by_tenant_id(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
        match = await seed_event(
            db_session,
            created_at=T0,
            target_tenant_id=tenant_a,
            target_tenant_slug="alpha",
        )
        await seed_event(
            db_session,
            created_at=T0 + timedelta(minutes=1),
            target_tenant_id=tenant_b,
            target_tenant_slug="beta",
        )
        await seed_event(
            db_session, created_at=T0 + timedelta(minutes=2), target_tenant_id=None
        )

        response = await client.get(
            ENDPOINT, params={"tenant_id": tenant_a}, headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert [item["id"] for item in body["items"]] == [match.id]
        assert body["total"] == 1

    async def test_filter_by_user_id_is_the_target_user(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """user_id filtra target_user_id (el afectado), no al actor."""
        admin = await seed_admin(db_session)
        match = await seed_event(
            db_session, created_at=T0, target_user_id=7, target_user_email="t7@x.com"
        )
        await seed_event(
            db_session,
            created_at=T0 + timedelta(minutes=1),
            target_user_id=8,
            target_user_email="t8@x.com",
        )

        response = await client.get(
            ENDPOINT, params={"user_id": 7}, headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert [item["id"] for item in body["items"]] == [match.id]
        assert body["total"] == 1

    async def test_filter_by_action(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        match = await seed_event(
            db_session, created_at=T0, action="membership.remove"
        )
        await seed_event(
            db_session, created_at=T0 + timedelta(minutes=1), action="user.lock"
        )

        response = await client.get(
            ENDPOINT, params={"action": "membership.remove"}, headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert [item["id"] for item in body["items"]] == [match.id]
        assert body["total"] == 1

    async def test_from_and_to_bounds_are_inclusive(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """from/to son inclusivos sobre created_at (ISO con offset)."""
        admin = await seed_admin(db_session)
        first = await seed_event(db_session, created_at=T0)
        middle = await seed_event(db_session, created_at=T0 + timedelta(hours=1))
        last = await seed_event(db_session, created_at=T0 + timedelta(hours=2))

        def iso(dt: datetime) -> str:
            return dt.replace(tzinfo=timezone.utc).isoformat()

        # Solo from → [last, middle]
        response = await client.get(
            ENDPOINT, params={"from": iso(T0 + timedelta(hours=1))},
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK
        assert [i["id"] for i in response.json()["items"]] == [last.id, middle.id]
        assert response.json()["total"] == 2

        # Solo to → [middle, first]
        response = await client.get(
            ENDPOINT, params={"to": iso(T0 + timedelta(hours=1))},
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK
        assert [i["id"] for i in response.json()["items"]] == [middle.id, first.id]
        assert response.json()["total"] == 2

        # from == to → exactamente el del medio (ambos límites inclusivos)
        response = await client.get(
            ENDPOINT,
            params={"from": iso(T0 + timedelta(hours=1)), "to": iso(T0 + timedelta(hours=1))},
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_200_OK
        assert [i["id"] for i in response.json()["items"]] == [middle.id]
        assert response.json()["total"] == 1

    async def test_combined_filters(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """tenant + user + action a la vez: solo la intersección, total exacto."""
        admin = await seed_admin(db_session)
        tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
        match = await seed_event(
            db_session,
            created_at=T0,
            action="membership.remove",
            target_user_id=7,
            target_tenant_id=tenant_a,
        )
        await seed_event(
            db_session,
            created_at=T0 + timedelta(minutes=1),
            action="membership.remove",
            target_user_id=7,
            target_tenant_id=tenant_b,
        )
        await seed_event(
            db_session,
            created_at=T0 + timedelta(minutes=2),
            action="membership.remove",
            target_user_id=8,
            target_tenant_id=tenant_a,
        )
        await seed_event(
            db_session,
            created_at=T0 + timedelta(minutes=3),
            action="user.status",
            target_user_id=7,
            target_tenant_id=tenant_a,
        )

        response = await client.get(
            ENDPOINT,
            params={
                "tenant_id": tenant_a,
                "user_id": 7,
                "action": "membership.remove",
            },
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert [item["id"] for item in body["items"]] == [match.id]
        assert body["total"] == 1


# ── Paginación ────────────────────────────────────────────────────


class TestAuditEventsPagination:
    async def test_limit_offset_page_and_total(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """La página se corta con limit/offset; total cuenta TODAS las filas."""
        admin = await seed_admin(db_session)
        events = [
            await seed_event(db_session, created_at=T0 + timedelta(minutes=i))
            for i in range(5)
        ]  # events[4] es el más reciente

        async def page(params: dict) -> dict:
            response = await client.get(
                ENDPOINT, params=params, headers=auth_headers(admin)
            )
            assert response.status_code == status.HTTP_200_OK
            return response.json()

        first = await page({"limit": 2})
        assert [i["id"] for i in first["items"]] == [events[4].id, events[3].id]
        assert first["total"] == 5

        second = await page({"limit": 2, "offset": 2})
        assert [i["id"] for i in second["items"]] == [events[2].id, events[1].id]
        assert second["total"] == 5

        third = await page({"limit": 2, "offset": 4})
        assert [i["id"] for i in third["items"]] == [events[0].id]
        assert third["total"] == 5

        beyond = await page({"limit": 2, "offset": 99})
        assert beyond["items"] == []
        assert beyond["total"] == 5

    async def test_limit_above_200_is_rejected(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """limit > 200 → 422 (rechazo, no recorte silencioso)."""
        admin = await seed_admin(db_session)
        response = await client.get(
            ENDPOINT, params={"limit": 201}, headers=auth_headers(admin)
        )
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    async def test_negative_offset_is_rejected(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """offset < 0 → 422."""
        admin = await seed_admin(db_session)
        response = await client.get(
            ENDPOINT, params={"offset": -1}, headers=auth_headers(admin)
        )
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    async def test_malformed_timestamp_is_rejected(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """from/to que no son ISO 8601 → 422 (no se ignora el filtro)."""
        admin = await seed_admin(db_session)
        response = await client.get(
            ENDPOINT, params={"from": "not-a-date"}, headers=auth_headers(admin)
        )
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


# ── Forma de la respuesta (AuditEventOut / AuditEventList) ────────


class TestAuditEventsResponseShape:
    async def test_response_matches_schemas(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """{ items, total } con las 12 columnas y sus tipos."""
        admin = await seed_admin(db_session)
        event = await seed_event(
            db_session,
            created_at=T0,
            actor_user_id=admin.id,
            actor_email="admin@example.com",
            actor_role="ADMIN",
            action="user.role",
            target_user_id=42,
            target_user_email="target@example.com",
            target_tenant_id=str(uuid.uuid4()),
            target_tenant_slug="alpha",
            details={"from": "USER", "to": "MANAGER"},
            ip="203.0.113.9",
        )

        response = await client.get(ENDPOINT, headers=auth_headers(admin))

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert set(body) == {"items", "total"}
        assert isinstance(body["total"], int)

        assert len(body["items"]) == 1
        item = body["items"][0]
        assert set(item) == EVENT_KEYS
        assert item["id"] == event.id
        assert isinstance(item["created_at"], str)
        assert item["actor_user_id"] == admin.id
        assert item["actor_email"] == "admin@example.com"
        assert item["actor_role"] == "ADMIN"
        assert item["action"] == "user.role"
        assert item["target_user_id"] == 42
        assert item["target_user_email"] == "target@example.com"
        assert item["target_tenant_slug"] == "alpha"
        assert item["details"] == {"from": "USER", "to": "MANAGER"}
        assert item["ip"] == "203.0.113.9"

    async def test_optional_columns_are_null_in_response(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Los campos anulables devuelven null (evento de sistema)."""
        admin = await seed_admin(db_session)
        await seed_event(
            db_session,
            created_at=T0,
            actor_user_id=None,
            actor_email=None,
            actor_role=None,
            target_user_id=None,
            target_user_email=None,
            target_tenant_id=None,
            target_tenant_slug=None,
            details=None,
            ip=None,
        )

        response = await client.get(ENDPOINT, headers=auth_headers(admin))

        assert response.status_code == status.HTTP_200_OK
        item = response.json()["items"][0]
        for key in EVENT_KEYS - {"id", "created_at", "action"}:
            assert item[key] is None, key
