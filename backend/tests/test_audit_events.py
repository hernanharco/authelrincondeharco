"""
Tests de admin-audit-log T1 (S1, S2) — modelo, DDL idempotente y hooks.

Contrato que protegen:
- S1: `admin_audit_events` existe (create_all la crea por test) y el DDL
  idempotente de `app/db/migrations.py` la reconstruye con sus 3 índices
  si falta.
- S2: cada acción registrada escribe EXACTAMENTE un evento con actor /
  target / tenant / action / details en la misma transacción que la
  acción; una acción denegada (403) o fallida (404/422) NO deja evento;
  las llamadas internas sin actor (sistema) guardan los campos de actor
  en NULL.

Sin red: httpx.AsyncClient sobre ASGITransport + SQLite (aiosqlite),
mismo patrón que tests/test_membership_endpoints.py.
"""
import uuid
from typing import Optional

import pytest
from fastapi import status
from httpx import AsyncClient
from sqlalchemy import inspect, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.db.migrations import apply_idempotent_migrations
from app.models.audit_event import AuditEvent
from app.models.tenant import Tenant
from app.models.user import User, UserRole, UserStatus
from app.models.user_tenant import UserTenant
from app.repositories.UserRepository import UserRepository
from app.services.membership.MembershipService import MembershipService
from app.services.user.UserService import UserService

pytestmark = pytest.mark.asyncio


# ── Helpers (mismo patrón que test_membership_endpoints) ──────────


def auth_headers(user: User, extra: Optional[dict] = None) -> dict:
    token = create_access_token(subject=str(user.id))
    headers = {"Authorization": f"Bearer {token}"}
    if extra:
        headers.update(extra)
    return headers


async def seed_user(db_session: AsyncSession, **overrides) -> User:
    defaults = dict(
        username=f"user{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        full_name="Audit User",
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


async def seed_tenant(db_session: AsyncSession) -> Tenant:
    tenant = Tenant(
        id=str(uuid.uuid4()),
        slug=f"tenant{uuid.uuid4().hex[:6]}",
        name="Audit Tenant",
    )
    db_session.add(tenant)
    await db_session.commit()
    await db_session.refresh(tenant)
    return tenant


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


async def events_of(db_session: AsyncSession) -> list[AuditEvent]:
    result = await db_session.execute(select(AuditEvent))
    return list(result.scalars().all())


# ── S2: membresía (add / remove) ──────────────────────────────────


class TestMembershipAuditEvents:
    async def test_remove_member_writes_one_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """DELETE → un solo evento con actor/target/tenant/detalles/ip."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        tenant = await seed_tenant(db_session)
        member = await seed_user(db_session)
        await seed_membership(db_session, member, tenant)

        response = await client.delete(
            f"/api/v1/tenants/{tenant.id}/users/{member.id}",
            headers=auth_headers(admin, {"X-Forwarded-For": "203.0.113.7"}),
        )

        assert response.status_code == status.HTTP_200_OK
        events = await events_of(db_session)
        assert len(events) == 1

        event = events[0]
        assert event.action == "membership.remove"
        assert event.actor_user_id == admin.id
        assert event.actor_email == "admin@example.com"
        assert event.actor_role == "ADMIN"
        assert event.target_user_id == member.id
        assert event.target_user_email == member.email
        assert event.target_tenant_id == tenant.id
        assert event.target_tenant_slug == tenant.slug
        assert event.details["from"] == "USER"
        assert event.details["to"] is None
        assert event.details["target_user_id"] == member.id
        assert event.details["target_user_email"] == member.email
        assert event.details["target_tenant_id"] == tenant.id
        assert event.details["target_tenant_slug"] == tenant.slug
        assert event.ip == "203.0.113.7"
        assert event.created_at is not None

    async def test_add_member_writes_one_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """POST → un solo evento membership.add con el rol dado."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        tenant = await seed_tenant(db_session)
        member = await seed_user(db_session)

        response = await client.post(
            f"/api/v1/tenants/{tenant.id}/users",
            json={"user_id": member.id, "role": "MANAGER"},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_200_OK
        events = await events_of(db_session)
        assert len(events) == 1

        event = events[0]
        assert event.action == "membership.add"
        assert event.actor_user_id == admin.id
        assert event.actor_email == "admin@example.com"
        assert event.actor_role == "ADMIN"
        assert event.target_user_id == member.id
        assert event.target_user_email == member.email
        assert event.target_tenant_id == tenant.id
        assert event.target_tenant_slug == tenant.slug
        assert event.details["from"] is None
        assert event.details["to"] == "MANAGER"

    async def test_add_existing_member_is_noop_without_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Alta idempotente (ya es miembro): no cambió nada → sin evento."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        tenant = await seed_tenant(db_session)
        member = await seed_user(db_session)
        await seed_membership(db_session, member, tenant)

        response = await client.post(
            f"/api/v1/tenants/{tenant.id}/users",
            json={"user_id": member.id},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_200_OK
        assert await events_of(db_session) == []

    async def test_remove_non_member_leaves_no_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """404 (no es miembro): la validación falla antes → sin evento."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        tenant = await seed_tenant(db_session)
        member = await seed_user(db_session)

        response = await client.delete(
            f"/api/v1/tenants/{tenant.id}/users/{member.id}",
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert await events_of(db_session) == []

    async def test_add_unknown_tenant_leaves_no_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """404 (tenant inexistente): sin evento."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        member = await seed_user(db_session)

        response = await client.post(
            f"/api/v1/tenants/{uuid.uuid4()}/users",
            json={"user_id": member.id},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert await events_of(db_session) == []

    async def test_forbidden_remove_leaves_no_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """403 (no admin): la acción se deniega → sin evento."""
        plain = await seed_user(
            db_session, username="plain", email="plain@example.com",
            role=UserRole.USER,
        )
        tenant = await seed_tenant(db_session)
        member = await seed_user(db_session)
        await seed_membership(db_session, member, tenant)

        response = await client.delete(
            f"/api/v1/tenants/{tenant.id}/users/{member.id}",
            headers=auth_headers(plain),
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert await events_of(db_session) == []

    async def test_invalid_membership_role_leaves_no_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """422 (rol fuera de MembershipRole, rechazado por Pydantic): sin evento."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        tenant = await seed_tenant(db_session)
        member = await seed_user(db_session)

        response = await client.post(
            f"/api/v1/tenants/{tenant.id}/users",
            json={"user_id": member.id, "role": "SUPERADMIN"},
            headers=auth_headers(admin),
        )

        assert response.status_code == 422
        assert await events_of(db_session) == []

    async def test_service_call_without_actor_stores_null_actor(
        self, db_session: AsyncSession
    ):
        """Llamada interna de servicio (sin endpoint → sin actor): actor NULL."""
        tenant = await seed_tenant(db_session)
        member = await seed_user(db_session)
        await seed_membership(db_session, member, tenant)

        service = MembershipService(db_session)
        await service.remove_member(tenant_id=tenant.id, user_id=member.id)

        events = await events_of(db_session)
        assert len(events) == 1
        event = events[0]
        assert event.action == "membership.remove"
        assert event.actor_user_id is None
        assert event.actor_email is None
        assert event.actor_role is None
        assert event.target_user_id == member.id
        assert event.target_tenant_id == tenant.id


# ── S2: usuarios (status / role / lock / unlock) ──────────────────


class TestUserAuditEvents:
    async def test_status_change_writes_one_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """PATCH /users/{id}/status → un evento user.status con from/to."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        tenant = await seed_tenant(db_session)
        target = await seed_user(db_session, tenant_id=tenant.id)

        response = await client.patch(
            f"/api/v1/users/{target.id}/status",
            json={"status": "SUSPENDED"},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_200_OK
        events = await events_of(db_session)
        assert len(events) == 1

        event = events[0]
        assert event.action == "user.status"
        assert event.actor_user_id == admin.id
        assert event.actor_email == "admin@example.com"
        assert event.actor_role == "ADMIN"
        assert event.target_user_id == target.id
        assert event.target_user_email == target.email
        # Snapshot del tenant del usuario objetivo (columna + details)
        assert event.target_tenant_id == tenant.id
        assert event.target_tenant_slug == tenant.slug
        assert event.details["from"] == "ACTIVE"
        assert event.details["to"] == "SUSPENDED"
        assert event.details["target_user_id"] == target.id
        assert event.details["target_user_email"] == target.email
        assert event.details["target_tenant_id"] == tenant.id
        assert event.details["target_tenant_slug"] == tenant.slug

    async def test_role_change_writes_one_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """PATCH /users/{id}/role → un evento user.role con from/to."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        target = await seed_user(db_session)

        response = await client.patch(
            f"/api/v1/users/{target.id}/role",
            json={"role": "MANAGER"},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_200_OK
        events = await events_of(db_session)
        assert len(events) == 1

        event = events[0]
        assert event.action == "user.role"
        assert event.actor_user_id == admin.id
        assert event.target_user_id == target.id
        assert event.target_user_email == target.email
        assert event.details["from"] == "USER"
        assert event.details["to"] == "MANAGER"

    async def test_lock_and_unlock_write_one_event_each(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """PATCH /users/{id}/lock → user.lock al bloquear y user.unlock al abrir."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        target = await seed_user(db_session)

        lock = await client.patch(
            f"/api/v1/users/{target.id}/lock",
            json={"is_locked": True},
            headers=auth_headers(admin),
        )
        unlock = await client.patch(
            f"/api/v1/users/{target.id}/lock",
            json={"is_locked": False},
            headers=auth_headers(admin),
        )

        assert lock.status_code == status.HTTP_200_OK
        assert unlock.status_code == status.HTTP_200_OK
        events = await events_of(db_session)
        assert len(events) == 2

        by_action = {event.action: event for event in events}
        assert set(by_action) == {"user.lock", "user.unlock"}

        locked = by_action["user.lock"]
        assert locked.actor_user_id == admin.id
        assert locked.target_user_id == target.id
        assert locked.details["from"] is False
        assert locked.details["to"] is True

        unlocked = by_action["user.unlock"]
        assert unlocked.actor_user_id == admin.id
        assert unlocked.target_user_id == target.id
        assert unlocked.details["from"] is True
        assert unlocked.details["to"] is False

    async def test_forbidden_status_change_leaves_no_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """403 (no admin): la acción se deniega → sin evento."""
        plain = await seed_user(
            db_session, username="plain", email="plain@example.com",
            role=UserRole.USER,
        )
        target = await seed_user(db_session)

        response = await client.patch(
            f"/api/v1/users/{target.id}/status",
            json={"status": "SUSPENDED"},
            headers=auth_headers(plain),
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert await events_of(db_session) == []

    async def test_unknown_user_status_change_leaves_no_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """404 (usuario inexistente): sin evento."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )

        response = await client.patch(
            "/api/v1/users/999999/status",
            json={"status": "SUSPENDED"},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert await events_of(db_session) == []

    async def test_invalid_status_payload_leaves_no_event(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """422 (estado inválido, rechazado por Pydantic): sin evento."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        target = await seed_user(db_session)

        response = await client.patch(
            f"/api/v1/users/{target.id}/status",
            json={"status": "NOT_A_STATUS"},
            headers=auth_headers(admin),
        )

        assert response.status_code == 422
        assert await events_of(db_session) == []

    async def test_service_call_without_actor_stores_null_actor(
        self, db_session: AsyncSession
    ):
        """Llamada interna de servicio (sin actor): campos de actor NULL."""
        admin = await seed_user(
            db_session, username="admin", email="admin@example.com",
            role=UserRole.ADMIN,
        )
        target = await seed_user(db_session)

        user_service = UserService(db_session, UserRepository(db_session))
        await user_service.update_user_status(
            target.id, UserStatus.SUSPENDED, admin
        )

        events = await events_of(db_session)
        assert len(events) == 1
        event = events[0]
        assert event.action == "user.status"
        assert event.actor_user_id is None
        assert event.actor_email is None
        assert event.actor_role is None
        assert event.target_user_id == target.id
        assert event.details["from"] == "ACTIVE"
        assert event.details["to"] == "SUSPENDED"


# ── S1: DDL idempotente en app/db/migrations.py ───────────────────


class TestAuditEventTableMigration:
    async def test_idempotent_ddl_recreates_missing_table(
        self, db_session: AsyncSession
    ):
        """Si la tabla falta (BD previa a la feature), el DDL la crea completa."""
        await db_session.execute(text("DROP TABLE admin_audit_events"))
        await db_session.commit()

        conn = await db_session.connection()
        # El retorno sigue siendo solo de columnas de `users` (contrato
        # existente): la creación de la tabla se loguea, no se retorna.
        assert await apply_idempotent_migrations(conn) == []

        def _describe(sync_conn):
            inspector = inspect(sync_conn)
            columns = [
                column["name"]
                for column in inspector.get_columns("admin_audit_events")
            ]
            indexes = [
                index["name"]
                for index in inspector.get_indexes("admin_audit_events")
            ]
            return columns, indexes

        columns, indexes = await conn.run_sync(_describe)
        assert {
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
        } <= set(columns)
        assert {
            "ix_admin_audit_events_created_at",
            "ix_admin_audit_events_target_tenant_id",
            "ix_admin_audit_events_target_user_id",
        } <= set(indexes)

    async def test_idempotent_ddl_is_noop_when_table_exists(
        self, db_session: AsyncSession
    ):
        """Con la tabla ya creada por create_all no hay cambios (sin errores)."""
        conn = await db_session.connection()
        assert await apply_idempotent_migrations(conn) == []


class TestAuditDdlPostgresShape:
    """PostgreSQL no admite el nombre de indice calificado con esquema."""

    def test_postgres_ddl_index_names_are_unqualified(self, monkeypatch):
        from types import SimpleNamespace
        from app.db import migrations as migrations_mod

        class _FakeDialect:
            name = "postgresql"

        fake_conn = SimpleNamespace(dialect=_FakeDialect())
        monkeypatch.setattr(
            migrations_mod,
            "inspect",
            lambda _c: SimpleNamespace(default_schema_name="authharco"),
        )
        statements = migrations_mod._audit_ddl_statements(fake_conn)
        assert "authharco.admin_audit_events" in statements[0]
        assert "REFERENCES authharco.users(id)" in statements[0]
        for stmt in statements[1:]:
            assert stmt.startswith("CREATE INDEX IF NOT EXISTS ix_"), stmt
            assert " ON authharco.admin_audit_events " in stmt
            assert "authharco.ix_" not in stmt
