"""
Tests del saludo automático de cumpleaños (holiday-greetings, T2 — spec S4).

Contrato:
- `BirthdayNotifier.notify_if_due(today=None)` en
  `app/services/greetings/BirthdayNotifier.py`:
  * sólo usuarios ACTIVOS con email cuyo `birth_date` coincide en día/mes;
  * sólo la festividad `is_birthday=true` ACTIVA;
  * `birthday_notified_at` se registra SÓLO si Resend aceptó el correo;
  * idempotente en el mismo año (segunda llamada no reenvía);
  * vuelve a enviar en un año calendario posterior;
  * un fallo individual no aborta al resto;
  * fail-open sin RESEND_API_KEY (sin HTTP, sin marca, sin excepción);
  * por defecto el día rige en Europe/Madrid.
- Columnas `birth_date` / `birthday_notified_at` en `users`: migración
  idempotente + `birth_date` visible en UserResponse (perfil y PUT).
"""
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import status
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.db.migrations import apply_idempotent_migrations
from app.models.celebration import Celebration
from app.models.user import User, UserRole, UserStatus
from app.services.greetings import BirthdayNotifier as notifier_module
from app.services.greetings.BirthdayNotifier import BirthdayNotifier

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/greetings"
RESEND_URL = "https://api.resend.com/emails"
MADRID = ZoneInfo("Europe/Madrid")


# ── Helpers ──────────────────────────────────────────────────────


def auth_headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=str(user.id))}"}


async def seed_user(db_session: AsyncSession, **overrides) -> User:
    defaults = dict(
        username=f"user{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        full_name="Birthday User",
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
        username=f"admin{uuid.uuid4().hex[:6]}",
        email="admin@example.com",
        role=UserRole.ADMIN,
    )


async def seed_birthday_celebration(
    db_session: AsyncSession, **overrides
) -> Celebration:
    defaults = dict(
        name="Cumpleaños",
        slug="cumpleanos",
        month=None,
        day=None,
        message="¡Feliz cumpleaños! Que tu día esté lleno de alegría.",
        is_birthday=True,
        is_active=True,
    )
    defaults.update(overrides)
    celebration = Celebration(**defaults)
    db_session.add(celebration)
    await db_session.commit()
    await db_session.refresh(celebration)
    return celebration


async def refresh(db_session: AsyncSession, user: User) -> User:
    await db_session.refresh(user)
    return user


class ResendRecorder:
    """Intercepta sólo la llamada a Resend; `fail_for` simula el fallo
    de UN destinatario concreto."""

    def __init__(self, error: Exception | None = None, fail_for: str | None = None):
        self.calls: list[dict] = []
        self.error = error
        self.fail_for = fail_for

    async def handle(self, url: str, **kwargs) -> httpx.Response:
        if url != RESEND_URL:
            raise AssertionError(f"POST inesperado: {url}")
        self.calls.append({"url": url, **kwargs})
        recipients = kwargs.get("json", {}).get("to", [])
        if self.error is not None and (
            self.fail_for is None or self.fail_for in recipients
        ):
            raise self.error
        return httpx.Response(
            200, json={"id": "email_1"}, request=httpx.Request("POST", url)
        )

    @property
    def recipients(self) -> list[str]:
        return sorted(
            call["json"]["to"][0] for call in self.calls
        )


@pytest.fixture
def resend(monkeypatch):
    """API key presente + POST de httpx interceptado."""
    monkeypatch.setattr(settings, "resend_api_key", "re_test_key_123")

    def _install(
        error: Exception | None = None, fail_for: str | None = None
    ) -> ResendRecorder:
        installed = ResendRecorder(error, fail_for)

        async def fake_post(self, url, **kwargs):
            return await installed.handle(url, **kwargs)

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
        return installed

    _install()
    return _install


# ── S4: a quién llega y quién queda marcado ──────────────────────


class TestBirthdayNotifierDelivery:
    async def test_due_user_receives_greeting_and_is_marked(
        self, db_session: AsyncSession, resend
    ):
        celebration = await seed_birthday_celebration(db_session)
        user = await seed_user(
            db_session,
            email="cumple@example.com",
            birth_date=date(1990, 7, 15),
        )
        recorder = resend()

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 1
        assert recorder.recipients == ["cumple@example.com"]
        payload = recorder.calls[0]["json"]
        assert payload["subject"] == "¡Feliz Cumpleaños!"
        assert "¡Feliz cumpleaños!" in payload["html"]
        assert (
            '<img src="http://localhost:8000/api/v1/greetings/card/cumpleanos.svg"'
            in payload["html"]
        )
        # Se registra el aviso anual. La columna es "DateTime con zona"
        # (timezone=True → timestamptz en Postgres); SQLite, que sólo se
        # usa en tests, no redondea el offset en el roundtrip.
        marked = await refresh(db_session, user)
        assert marked.birthday_notified_at is not None
        assert User.__table__.c.birthday_notified_at.type.timezone is True

    async def test_only_active_users_with_email_and_matching_date(
        self, db_session: AsyncSession, resend
    ):
        await seed_birthday_celebration(db_session)
        due = await seed_user(
            db_session, email="due@example.com", birth_date=date(1990, 7, 15)
        )
        await seed_user(
            db_session,
            email="inactiva@example.com",
            birth_date=date(1991, 7, 15),
            is_active=False,
            status=UserStatus.INACTIVE,
        )
        await seed_user(
            db_session, email="", birth_date=date(1992, 7, 15)
        )
        await seed_user(
            db_session, email="otro@example.com", birth_date=date(1993, 8, 15)
        )
        recorder = resend()

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 1
        assert recorder.recipients == ["due@example.com"]

    async def test_sends_nothing_without_active_birthday_celebration(
        self, db_session: AsyncSession, resend
    ):
        """Sin festividad cumpleaños activa no se envía nada."""
        await seed_user(
            db_session, email="due@example.com", birth_date=date(1990, 7, 15)
        )
        recorder = resend()

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 0
        assert recorder.calls == []

    async def test_inactive_birthday_celebration_is_not_used(
        self, db_session: AsyncSession, resend
    ):
        await seed_birthday_celebration(db_session, is_active=False)
        await seed_user(
            db_session, email="due@example.com", birth_date=date(1990, 7, 15)
        )
        recorder = resend()

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 0
        assert recorder.calls == []


class TestBirthdayNotifierSafety:
    async def test_not_marked_when_send_is_not_accepted(
        self, db_session: AsyncSession, resend
    ):
        """Sin envío aceptado no se registra el aviso (se reintentará)."""
        await seed_birthday_celebration(db_session)
        user = await seed_user(
            db_session,
            email="due@example.com",
            birth_date=date(1990, 7, 15),
        )
        resend(error=httpx.ConnectError("boom"))

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 0
        assert (await refresh(db_session, user)).birthday_notified_at is None

    async def test_individual_failure_does_not_abort_the_rest(
        self, db_session: AsyncSession, resend
    ):
        await seed_birthday_celebration(db_session)
        failing = await seed_user(
            db_session,
            email="rota@example.com",
            birth_date=date(1990, 7, 15),
        )
        healthy = await seed_user(
            db_session,
            email="sana@example.com",
            birth_date=date(1988, 7, 15),
        )
        recorder = resend(error=httpx.ConnectError("boom"), fail_for="rota@example.com")

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 1
        assert recorder.recipients == ["rota@example.com", "sana@example.com"]
        # El que falló queda sin marca (reintentable); el sano, marcado.
        assert (await refresh(db_session, failing)).birthday_notified_at is None
        assert (await refresh(db_session, healthy)).birthday_notified_at is not None

    async def test_fail_open_without_api_key_makes_no_http(
        self, db_session: AsyncSession, monkeypatch
    ):
        """Sin RESEND_API_KEY: log + 0 envíos, sin HTTP y sin excepción."""
        assert settings.resend_api_key is None  # fixture autouse de conftest
        await seed_birthday_celebration(db_session)
        user = await seed_user(
            db_session,
            email="due@example.com",
            birth_date=date(1990, 7, 15),
        )

        async def forbidden_post(self, url, **kwargs):
            raise AssertionError("no debería llamarse a Resend sin API key")

        monkeypatch.setattr(httpx.AsyncClient, "post", forbidden_post)

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 0
        assert (await refresh(db_session, user)).birthday_notified_at is None


# ── S4: idempotencia anual ───────────────────────────────────────


class TestBirthdayNotifierIdempotency:
    async def test_second_call_same_year_does_not_resend(
        self, db_session: AsyncSession, resend
    ):
        await seed_birthday_celebration(db_session)
        user = await seed_user(
            db_session,
            email="due@example.com",
            birth_date=date(1990, 7, 15),
        )
        recorder = resend()

        first = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )
        marked_at = (await refresh(db_session, user)).birthday_notified_at
        second = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert first == 1
        assert second == 0
        assert len(recorder.calls) == 1
        # La marca no se reescribe en el mismo año.
        assert (await refresh(db_session, user)).birthday_notified_at == marked_at

    async def test_resends_in_a_later_year(
        self, db_session: AsyncSession, resend
    ):
        """Aviso del año anterior no bloquea el año en curso."""
        await seed_birthday_celebration(db_session)
        user = await seed_user(
            db_session,
            email="due@example.com",
            birth_date=date(1990, 7, 15),
            birthday_notified_at=datetime(2025, 7, 15, 9, 0, tzinfo=timezone.utc),
        )
        recorder = resend()

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 7, 15)
        )

        assert sent == 1
        assert recorder.recipients == ["due@example.com"]
        marked = (await refresh(db_session, user)).birthday_notified_at
        assert marked is not None
        assert marked.year == 2026

    async def test_mark_from_new_year_eve_counts_as_current_year(
        self, db_session: AsyncSession, resend
    ):
        """El año se compara en Europe/Madrid: un aviso del 31-dic 23:30 UTC
        (ya 1-ene en Madrid) cuenta como aviso del año en curso."""
        await seed_birthday_celebration(db_session)
        await seed_user(
            db_session,
            email="due@example.com",
            birth_date=date(1990, 1, 1),
            # 31-dic 23:30 UTC = 1-ene 00:30 en Madrid
            birthday_notified_at=datetime(2025, 12, 31, 23, 30, tzinfo=timezone.utc),
        )
        recorder = resend()

        sent = await BirthdayNotifier(db_session).notify_if_due(
            today=date(2026, 1, 1)
        )

        assert sent == 0
        assert recorder.calls == []


# ── S4: zona horaria por defecto ─────────────────────────────────


class TestBirthdayNotifierTimezone:
    async def test_default_today_comes_from_madrid(
        self, db_session: AsyncSession, resend, monkeypatch
    ):
        """Sin `today` el día rige en Europe/Madrid (wiring observable)."""
        await seed_birthday_celebration(db_session)
        await seed_user(
            db_session,
            email="due@example.com",
            birth_date=date(1990, 7, 15),
        )
        recorder = resend()
        monkeypatch.setattr(
            notifier_module, "madrid_today", lambda: date(2026, 7, 15)
        )

        sent = await BirthdayNotifier(db_session).notify_if_due()

        assert sent == 1
        assert recorder.recipients == ["due@example.com"]


# ── S4: birth_date en users (modelo, migración y API) ────────────


class TestBirthDateColumns:
    async def test_profile_update_allows_birth_date(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        user = await seed_user(db_session)

        response = await client.patch(
            f"/api/v1/users/{user.id}/profile",
            json={"birth_date": "1990-07-15"},
            headers=auth_headers(user),
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["birth_date"] == "1990-07-15"
        # UserResponse (GET /users/{id}) también la expone.
        admin = await seed_admin(db_session)
        fetched = await client.get(
            f"/api/v1/users/{user.id}", headers=auth_headers(admin)
        )
        assert fetched.json()["birth_date"] == "1990-07-15"

    async def test_user_update_allows_birth_date(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        target = await seed_user(db_session)

        response = await client.put(
            f"/api/v1/users/{target.id}",
            json={"birth_date": "1991-03-03"},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["birth_date"] == "1991-03-03"

    async def test_migration_adds_birthday_columns_idempotently(
        self, db_session: AsyncSession
    ):
        """USER_COLUMNS agrega las 2 columnas que faltan; reejecutar no hace nada."""
        await db_session.execute(
            text("ALTER TABLE users DROP COLUMN birth_date")
        )
        await db_session.execute(
            text("ALTER TABLE users DROP COLUMN birthday_notified_at")
        )
        await db_session.commit()

        conn = await db_session.connection()
        added = await apply_idempotent_migrations(conn)

        assert added == ["birth_date", "birthday_notified_at"]
        assert await apply_idempotent_migrations(conn) == []
