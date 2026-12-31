"""
Tests del correo de felicitación (holiday-greetings, T2 — spec S3).

Contrato:
- Plantilla `greeting_subject` / `greeting_html` / `greeting_text` en
  español, HTML tabular inline coherente con approval_email_template.py,
  marca RINCOM.ES, saludo con el nombre del usuario, mensaje de la
  festividad y la tarjeta como `<img src="{card_url}">`.
- `EmailService.send_greeting_email(user, celebration)` fail-open: sin
  RESEND_API_KEY o sin email → log y False (sin llamada HTTP); aceptado por
  Resend → True; `httpx.HTTPError` se propaga al caller.
- `POST /greetings/celebrations/{id}/send` (admin): responde
  `{total, sent, skipped, failed}` exacto, 404 si la festividad no existe,
  400 si es la de cumpleaños (sin enviar nada), el fallo de un usuario no
  aborta al resto, y sólo los usuarios activos con email reciben correo.

Sin red: httpx.AsyncClient sobre ASGITransport + SQLite (aiosqlite), mismo
patrón que tests/test_approval_email.py.
"""
import uuid

import httpx
import pytest
from fastapi import status
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.models.celebration import Celebration
from app.models.user import User, UserRole, UserStatus
from app.services.email.EmailService import EmailService
from app.services.email.greeting_email_template import (
    greeting_html,
    greeting_subject,
    greeting_text,
)

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/greetings"
RESEND_URL = "https://api.resend.com/emails"


# ── Helpers (mismo patrón que test_approval_email) ───────────────


async def seed_user(db_session: AsyncSession, **overrides) -> User:
    defaults = dict(
        username=f"user{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        full_name="Greeting User",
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


async def seed_celebration(db_session: AsyncSession, **overrides) -> Celebration:
    defaults = dict(
        name="Navidad",
        slug="navidad",
        month=12,
        day=25,
        message="¡Feliz Navidad! Que la alegría llene tu hogar.",
        is_birthday=False,
        is_active=True,
    )
    defaults.update(overrides)
    celebration = Celebration(**defaults)
    db_session.add(celebration)
    await db_session.commit()
    await db_session.refresh(celebration)
    return celebration


def auth_headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=str(user.id))}"}


class ResendRecorder:
    """Intercepta sólo la llamada a Resend y guarda los payloads.

    `fail_for` permite simular el fallo de UN destinatario concreto
    (los demás siguen enviándose).
    """

    def __init__(
        self,
        status_code: int = 200,
        error: Exception | None = None,
        fail_for: str | None = None,
    ):
        self.calls: list[dict] = []
        self.status_code = status_code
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
            self.status_code,
            json={"id": "email_1"},
            request=httpx.Request("POST", url),
        )

    @property
    def payloads(self) -> list[dict]:
        assert self.calls, "no se hizo ninguna llamada a Resend"
        return [call["json"] for call in self.calls]

    @property
    def recipients(self) -> list[str]:
        return sorted(
            email for payload in self.payloads for email in payload["to"]
        )


@pytest.fixture
def resend(monkeypatch):
    """API key presente + POST de httpx interceptado.

    Sólo se intercepta el POST a Resend: el test client TAMBIÉN usa
    `httpx.AsyncClient`, así que sus POST al endpoint deben pasar intactos.
    """
    monkeypatch.setattr(settings, "resend_api_key", "re_test_key_123")
    original_post = httpx.AsyncClient.post

    def _install(
        status_code: int = 200,
        error: Exception | None = None,
        fail_for: str | None = None,
    ) -> ResendRecorder:
        installed = ResendRecorder(status_code, error, fail_for)

        async def fake_post(self, url, **kwargs):
            if url != RESEND_URL:
                return await original_post(self, url, **kwargs)
            return await installed.handle(url, **kwargs)

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
        return installed

    _install()
    return _install


async def send_broadcast(
    client: AsyncClient, admin: User, celebration_id: int
) -> httpx.Response:
    return await client.post(
        f"{BASE}/celebrations/{celebration_id}/send",
        headers=auth_headers(admin),
    )


# ── S3: plantilla ────────────────────────────────────────────────


class TestGreetingTemplate:
    def test_subject_names_the_celebration(self):
        subject = greeting_subject("Navidad")
        assert "Navidad" in subject
        assert "Feliz" in subject

    def test_html_is_tabular_inline_with_card_image_and_brand(self):
        card = "https://api.example.com/api/v1/greetings/card/navidad.svg"
        html = greeting_html(
            "eliana", "¡Feliz Navidad! Que la alegría llene tu hogar.", card
        )

        # Estructura tabular con estilos inline (coherente con la plantilla
        # de aprobación).
        assert "<table" in html
        assert 'style="' in html
        # Saludo personalizado + mensaje de la festividad
        assert "eliana" in html
        assert "¡Feliz Navidad! Que la alegría llene tu hogar." in html
        # La tarjeta festiva como imagen con la URL absoluta
        assert f'<img src="{card}"' in html
        # Marca RINCOM.ES envuelta en un <a> explícito (mismo criterio que
        # approval_email_template: el texto suelto autolinkea al apex).
        assert '<a href="https://www.rincom.es"' in html
        assert "RINCOM.ES" in html

    def test_text_contains_message_and_card_url(self):
        card = "https://api.example.com/api/v1/greetings/card/navidad.svg"
        text = greeting_text("eliana", "¡Feliz Navidad!", card)

        assert "eliana" in text
        assert "¡Feliz Navidad!" in text
        assert card in text


# ── S3: EmailService.send_greeting_email ────────────────────────


class TestSendGreetingEmail:
    async def test_without_api_key_is_fail_open_and_makes_no_http(
        self, db_session: AsyncSession, monkeypatch
    ):
        """Sin RESEND_API_KEY: log + False, sin ninguna llamada HTTP."""
        user = await seed_user(db_session)
        celebration = await seed_celebration(db_session)
        assert settings.resend_api_key is None  # fixture autouse de conftest

        async def forbidden_post(self, url, **kwargs):
            raise AssertionError("no debería llamarse a Resend sin API key")

        monkeypatch.setattr(httpx.AsyncClient, "post", forbidden_post)

        sent = await EmailService(db_session).send_greeting_email(
            user, celebration
        )

        assert sent is False

    async def test_user_without_email_is_fail_open(
        self, db_session: AsyncSession, resend
    ):
        user = await seed_user(db_session, email="")
        celebration = await seed_celebration(db_session)
        recorder = resend()

        sent = await EmailService(db_session).send_greeting_email(
            user, celebration
        )

        assert sent is False
        assert recorder.calls == []

    async def test_accepted_returns_true_with_greeting_payload(
        self, db_session: AsyncSession, resend
    ):
        user = await seed_user(
            db_session,
            email="felices@example.com",
            full_name="eliana rincon ossa",
        )
        celebration = await seed_celebration(db_session)
        recorder = resend()

        sent = await EmailService(db_session).send_greeting_email(
            user, celebration
        )

        assert sent is True
        assert len(recorder.calls) == 1
        payload = recorder.payloads[0]
        assert payload["to"] == ["felices@example.com"]
        assert payload["from"] == settings.emails_from
        assert "Navidad" in payload["subject"]
        assert "eliana rincon ossa" in payload["html"]
        assert "¡Feliz Navidad!" in payload["html"]
        # La tarjeta viaja como <img> con la URL absoluta del backend
        assert (
            '<img src="http://localhost:8000/api/v1/greetings/card/navidad.svg"'
            in payload["html"]
        )
        assert (
            "http://localhost:8000/api/v1/greetings/card/navidad.svg"
            in payload["text"]
        )

    async def test_http_error_propagates(
        self, db_session: AsyncSession, resend
    ):
        """Fallo de red/HTTP: la excepción se propaga (la decide el caller)."""
        user = await seed_user(db_session)
        celebration = await seed_celebration(db_session)
        resend(error=httpx.ConnectError("boom"))

        with pytest.raises(httpx.HTTPError):
            await EmailService(db_session).send_greeting_email(
                user, celebration
            )


# ── S3: broadcast POST /greetings/celebrations/{id}/send ─────────


class TestBroadcastEndpoint:
    async def test_requires_token(self, client: AsyncClient):
        response = await client.post(f"{BASE}/celebrations/1/send")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_forbidden_for_non_admin(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        user = await seed_user(db_session)
        celebration = await seed_celebration(db_session)
        response = await client.post(
            f"{BASE}/celebrations/{celebration.id}/send",
            headers=auth_headers(user),
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

    async def test_404_when_celebration_does_not_exist(
        self, client: AsyncClient, db_session: AsyncSession, resend
    ):
        admin = await seed_admin(db_session)
        recorder = resend()

        response = await send_broadcast(client, admin, 999_999)

        assert response.status_code == status.HTTP_404_NOT_FOUND
        # Un rechazo no envía nada.
        assert recorder.calls == []

    async def test_400_for_birthday_sends_nothing(
        self, client: AsyncClient, db_session: AsyncSession, resend
    ):
        admin = await seed_admin(db_session)
        celebration = await seed_celebration(
            db_session,
            name="Cumpleaños",
            slug="cumpleanos",
            month=None,
            day=None,
            is_birthday=True,
        )
        await seed_user(db_session, email="cumple@example.com")
        recorder = resend()

        response = await send_broadcast(client, admin, celebration.id)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert recorder.calls == []

    async def test_counts_and_recipients_are_exact(
        self, client: AsyncClient, db_session: AsyncSession, resend
    ):
        admin = await seed_admin(db_session)
        celebration = await seed_celebration(db_session)
        with_mail = [
            await seed_user(db_session, email=f"u{i}@example.com")
            for i in range(3)
        ]
        await seed_user(db_session, email="")       # sin email → skipped
        await seed_user(db_session, is_active=False)  # inactiva → no cuenta
        recorder = resend()

        response = await send_broadcast(client, admin, celebration.id)

        assert response.status_code == status.HTTP_200_OK
        # total = usuarios activos (incluye al admin que ejecuta el envío);
        # los sin email quedan en skipped. Invariante: sent+skipped+failed == total.
        assert response.json() == {
            "total": 5,
            "sent": 4,
            "skipped": 1,
            "failed": 0,
        }
        # Quién recibe cada correo: todos los activos con email no vacío
        # (los 3 usuarios creados + el admin).
        assert recorder.recipients == [
            "admin@example.com",
            "u0@example.com",
            "u1@example.com",
            "u2@example.com",
        ]
        assert len(recorder.calls) == 4
        for payload in recorder.payloads:
            assert "¡Feliz Navidad!" in payload["html"]

    async def test_individual_failure_does_not_abort_the_rest(
        self, client: AsyncClient, db_session: AsyncSession, resend
    ):
        admin = await seed_admin(db_session)
        celebration = await seed_celebration(db_session)
        failing = await seed_user(db_session, email="roto@example.com")
        healthy = await seed_user(db_session, email="sano@example.com")
        recorder = resend(error=httpx.ConnectError("boom"), fail_for=failing.email)

        response = await send_broadcast(client, admin, celebration.id)

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "total": 3,  # admin + los 2 usuarios activos
            "sent": 2,
            "skipped": 0,
            "failed": 1,
        }
        # El destinatario sano y el admin recibieron su correo pese al fallo.
        assert recorder.recipients == [
            "admin@example.com",
            failing.email,
            healthy.email,
        ]

    async def test_without_api_key_everything_is_skipped(
        self, client: AsyncClient, db_session: AsyncSession, monkeypatch
    ):
        """Fail-open: sin RESEND_API_KEY no hay HTTP ni errores."""
        admin = await seed_admin(db_session)
        celebration = await seed_celebration(db_session)
        await seed_user(db_session, email="a@example.com")
        await seed_user(db_session, email="b@example.com")
        assert settings.resend_api_key is None  # fixture autouse de conftest
        original_post = httpx.AsyncClient.post

        async def forbidden_post(self, url, **kwargs):
            if url == RESEND_URL:
                raise AssertionError("no debería llamarse a Resend sin API key")
            return await original_post(self, url, **kwargs)

        monkeypatch.setattr(httpx.AsyncClient, "post", forbidden_post)

        response = await send_broadcast(client, admin, celebration.id)

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {
            "total": 3,  # admin + los 2 usuarios activos
            "sent": 0,
            "skipped": 3,
            "failed": 0,
        }


class TestGreetingCardBrandLink:
    def test_html_wraps_card_image_in_brand_link(self):
        """S8: la tarjeta del correo enlaza a la página de la marca."""
        html = greeting_html(
            "Ana", "¡Feliz Navidad!", "https://api.example.com/card/navidad.svg"
        )
        idx = html.index('<img src="https://api.example.com/card/navidad.svg"')
        before = html[:idx]
        assert before.rfind('<a href="https://www.rincom.es"') > before.rfind("</a>")
