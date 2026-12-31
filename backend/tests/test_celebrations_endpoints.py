"""
Tests del catálogo de festividades y de la tarjeta SVG
(holiday-greetings, T1 — specs S1 y S2).

S1 — Catálogo:
  * Seed idempotente de las 3 filas base (navidad, ano-nuevo, cumpleanos)
    en `app/db/migrations.py`: reejecutable, sin duplicar ni tocar filas
    propias del catálogo.
  * GET /greetings/celebrations sólo admin (401 sin token, 403 sin rol).
  * POST /greetings/celebrations admin → 201, slug único generado desde el
    nombre, `is_birthday=false`; body inválido → 422 SIN escribir nada.

S2 — Tarjeta:
  * GET /greetings/card/{slug}.svg pública (sin auth): 200 con
    `image/svg+xml; charset=utf-8`, 1200x630, título «¡Feliz {name}!»,
    marca RINCOM.ES y paleta propia por festividad (genérica para el resto).
  * 404 si el slug no existe o la festividad está inactiva.

Sin red: httpx.AsyncClient sobre ASGITransport + SQLite (aiosqlite), mismo
patrón que tests/test_audit_endpoints.py.
"""
import struct
import uuid

import pytest
from fastapi import status
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.db.migrations import apply_idempotent_migrations
from app.models.celebration import Celebration
from app.models.user import User, UserRole, UserStatus

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/greetings"

# Las 3 filas que el seed debe garantizar (S1).
SEED_SLUGS = {"navidad", "ano-nuevo", "cumpleanos"}

CELEBRATION_KEYS = {
    "id",
    "name",
    "slug",
    "month",
    "day",
    "message",
    "is_birthday",
    "is_active",
    "created_at",
    "updated_at",
}


# ── Helpers (mismo patrón que test_audit_endpoints) ──────────────


def auth_headers(user: User) -> dict:
    token = create_access_token(subject=str(user.id))
    return {"Authorization": f"Bearer {token}"}


async def seed_user(db_session: AsyncSession, **overrides) -> User:
    defaults = dict(
        username=f"user{uuid.uuid4().hex[:8]}",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        full_name="Greetings User",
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


async def seed_catalog(db_session: AsyncSession) -> None:
    """Corre el seed idempotente real (mismo camino que el arranque)."""
    conn = await db_session.connection()
    await apply_idempotent_migrations(conn)
    await db_session.commit()


async def seed_celebration(db_session: AsyncSession, **overrides) -> Celebration:
    """Inserta una festividad directamente (control total del estado)."""
    defaults = dict(
        name="Fiesta de Prueba",
        slug=f"fiesta-{uuid.uuid4().hex[:8]}",
        month=6,
        day=15,
        message="¡Feliz fiesta de prueba!",
        is_birthday=False,
        is_active=True,
    )
    defaults.update(overrides)
    celebration = Celebration(**defaults)
    db_session.add(celebration)
    await db_session.commit()
    await db_session.refresh(celebration)
    return celebration


async def celebration_count(db_session: AsyncSession) -> int:
    result = await db_session.execute(
        select(func.count()).select_from(Celebration)
    )
    return int(result.scalar_one())


async def celebration_slugs(db_session: AsyncSession) -> list[str]:
    result = await db_session.execute(
        select(Celebration.slug).order_by(Celebration.slug)
    )
    return list(result.scalars().all())


# ── S1: seed idempotente en app/db/migrations.py ─────────────────


class TestSeedCatalog:
    async def test_seed_inserts_the_three_base_rows(
        self, db_session: AsyncSession
    ):
        await seed_catalog(db_session)

        result = await db_session.execute(
            select(Celebration).order_by(Celebration.slug)
        )
        rows = {row.slug: row for row in result.scalars().all()}

        assert set(rows) == SEED_SLUGS

        navidad = rows["navidad"]
        assert navidad.name == "Navidad"
        assert (navidad.month, navidad.day) == (12, 25)
        assert navidad.is_birthday is False
        assert navidad.is_active is True
        assert navidad.message.strip()

        ano = rows["ano-nuevo"]
        assert ano.name == "Año Nuevo"
        assert (ano.month, ano.day) == (1, 1)
        assert ano.is_birthday is False

        cumple = rows["cumpleanos"]
        assert cumple.name == "Cumpleaños"
        assert cumple.is_birthday is True
        assert cumple.month is None and cumple.day is None
        assert cumple.message.strip()

    async def test_seed_is_idempotent(self, db_session: AsyncSession):
        """Reejecutar el seed no duplica filas ni cambia los mensajes."""
        await seed_catalog(db_session)
        first = await celebration_slugs(db_session)
        messages_before = await db_session.execute(
            select(Celebration.slug, Celebration.message)
        )
        before = dict(messages_before.all())

        await seed_catalog(db_session)

        assert await celebration_slugs(db_session) == first
        assert len(first) == 3
        after = dict(
            (await db_session.execute(
                select(Celebration.slug, Celebration.message)
            )).all()
        )
        assert after == before

    async def test_seed_preserves_custom_celebrations(
        self, db_session: AsyncSession
    ):
        """Filas propias del catálogo no se tocan ni se duplican."""
        custom = await seed_celebration(
            db_session,
            name="Día del Cliente",
            slug="dia-del-cliente",
            month=10,
            day=3,
            message="¡Gracias por confiar en nosotros!",
        )

        await seed_catalog(db_session)
        await seed_catalog(db_session)

        slugs = await celebration_slugs(db_session)
        assert slugs == sorted([*SEED_SLUGS, "dia-del-cliente"])
        result = await db_session.execute(
            select(Celebration).where(Celebration.id == custom.id)
        )
        kept = result.scalar_one()
        assert kept.message == "¡Gracias por confiar en nosotros!"


# ── S1: forma Postgres/SQLite del seed ──────────────────────────


class TestSeedPostgresShape:
    """El seed va calificado con el esquema efectivo en Postgres
    (igual que admin_audit_events) y sin calificar en SQLite."""

    def test_postgres_seed_is_schema_qualified(self, monkeypatch):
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

        statements = migrations_mod._celebration_seed_statements(fake_conn)

        assert len(statements) == 1
        assert "INSERT INTO authharco.celebrations" in statements[0]
        assert "ON CONFLICT (slug) DO NOTHING" in statements[0]
        for slug in ("navidad", "ano-nuevo", "cumpleanos"):
            assert f"'{slug}'" in statements[0]
        # Cumpleaños sin fecha: month/day NULL.
        assert "NULL, NULL" in statements[0]

    def test_sqlite_seed_is_unqualified(self):
        from types import SimpleNamespace
        from app.db import migrations as migrations_mod

        class _FakeDialect:
            name = "sqlite"

        fake_conn = SimpleNamespace(dialect=_FakeDialect())

        statements = migrations_mod._celebration_seed_statements(fake_conn)

        assert "INSERT INTO celebrations" in statements[0]
        assert "authharco" not in statements[0]
        assert "ON CONFLICT (slug) DO NOTHING" in statements[0]


# ── S1: permisos del catálogo ────────────────────────────────────


class TestCelebrationsPermissions:
    async def test_list_requires_token(self, client: AsyncClient):
        response = await client.get(f"{BASE}/celebrations")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_list_forbidden_for_non_admin(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        user = await seed_user(db_session)
        response = await client.get(
            f"{BASE}/celebrations", headers=auth_headers(user)
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

    async def test_create_requires_token(self, client: AsyncClient):
        response = await client.post(f"{BASE}/celebrations", json={})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_create_forbidden_for_non_admin_writes_nothing(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        user = await seed_user(db_session)
        response = await client.post(
            f"{BASE}/celebrations",
            json={
                "name": "Fiesta Secreta",
                "month": 4,
                "day": 2,
                "message": "¡Feliz fiesta!",
            },
            headers=auth_headers(user),
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert await celebration_count(db_session) == 0


# ── S1: listado ──────────────────────────────────────────────────


class TestListCelebrations:
    async def test_admin_lists_seed_catalog(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        await seed_catalog(db_session)

        response = await client.get(
            f"{BASE}/celebrations", headers=auth_headers(admin)
        )

        assert response.status_code == status.HTTP_200_OK
        items = response.json()
        assert len(items) == 3
        assert {item["slug"] for item in items} == SEED_SLUGS
        for item in items:
            assert set(item.keys()) == CELEBRATION_KEYS

        navidad = next(i for i in items if i["slug"] == "navidad")
        assert navidad["name"] == "Navidad"
        assert navidad["month"] == 12
        assert navidad["day"] == 25
        assert navidad["is_birthday"] is False
        assert navidad["is_active"] is True


# ── S1: alta con slug único ──────────────────────────────────────


class TestCreateCelebration:
    async def test_create_returns_201_with_slug_from_name(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)

        response = await client.post(
            f"{BASE}/celebrations",
            json={
                "name": "Día del Trabajo",
                "month": 5,
                "day": 1,
                "message": "¡Feliz Día del Trabajo!",
            },
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_201_CREATED
        body = response.json()
        assert body["slug"] == "dia-del-trabajo"
        assert body["name"] == "Día del Trabajo"
        assert body["month"] == 5
        assert body["day"] == 1
        assert body["message"] == "¡Feliz Día del Trabajo!"
        assert body["is_birthday"] is False
        assert body["is_active"] is True
        assert isinstance(body["id"], int)

        # Efecto observable en la base: la fila existe con ese slug.
        assert await celebration_slugs(db_session) == ["dia-del-trabajo"]

    async def test_slug_is_unique_for_repeated_name(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        payload = {
            "name": "Fiesta de Verano",
            "month": 8,
            "day": 20,
            "message": "¡Feliz verano!",
        }

        first = await client.post(
            f"{BASE}/celebrations", json=payload, headers=auth_headers(admin)
        )
        second = await client.post(
            f"{BASE}/celebrations", json=payload, headers=auth_headers(admin)
        )

        assert first.status_code == status.HTTP_201_CREATED
        assert second.status_code == status.HTTP_201_CREATED
        assert first.json()["slug"] == "fiesta-de-verano"
        assert second.json()["slug"] != first.json()["slug"]
        assert await celebration_count(db_session) == 2

    async def test_invalid_month_422_writes_nothing(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        response = await client.post(
            f"{BASE}/celebrations",
            json={
                "name": "Mes Inválido",
                "month": 13,
                "day": 1,
                "message": "hola",
            },
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        # Un rechazo de validación no deja cambios en la base.
        assert await celebration_count(db_session) == 0

    async def test_invalid_day_422_writes_nothing(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        response = await client.post(
            f"{BASE}/celebrations",
            json={
                "name": "Día Inválido",
                "month": 5,
                "day": 32,
                "message": "hola",
            },
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert await celebration_count(db_session) == 0

    async def test_missing_message_422_writes_nothing(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        admin = await seed_admin(db_session)
        response = await client.post(
            f"{BASE}/celebrations",
            json={"name": "Sin Mensaje", "month": 5, "day": 1},
            headers=auth_headers(admin),
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert await celebration_count(db_session) == 0


# ── S2: tarjeta SVG pública ──────────────────────────────────────


class TestGreetingCard:
    async def test_card_is_public_svg_1200x630(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Sin auth: la tarjeta debe servirse a los clientes de correo."""
        await seed_catalog(db_session)

        response = await client.get(f"{BASE}/card/navidad.svg")

        assert response.status_code == status.HTTP_200_OK
        assert (
            response.headers["content-type"]
            == "image/svg+xml; charset=utf-8"
        )
        svg = response.text
        assert 'width="1200"' in svg
        assert 'height="630"' in svg
        assert "<svg" in svg

    async def test_card_title_and_brand_per_celebration(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_catalog(db_session)

        esperado = {
            "navidad": "¡Feliz Navidad!",
            "ano-nuevo": "¡Feliz Año Nuevo!",
            "cumpleanos": "¡Feliz Cumpleaños!",
        }
        for slug, titulo in esperado.items():
            response = await client.get(f"{BASE}/card/{slug}.svg")
            assert response.status_code == status.HTTP_200_OK
            assert titulo in response.text
            assert "RINCOM.ES" in response.text

    async def test_card_palettes_differ_per_celebration(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """Cada festividad tiene paleta propia; el resto usa la genérica."""
        import re

        await seed_catalog(db_session)
        admin = await seed_admin(db_session)

        # Festividad fuera de las 3 base → paleta genérica.
        response = await client.post(
            f"{BASE}/celebrations",
            json={
                "name": "Otro Festivo",
                "month": 3,
                "day": 9,
                "message": "¡Feliz día festivo!",
            },
            headers=auth_headers(admin),
        )
        assert response.status_code == status.HTTP_201_CREATED
        generica_slug = response.json()["slug"]

        cards = {}
        for slug in ["navidad", "ano-nuevo", "cumpleanos", generica_slug]:
            res = await client.get(f"{BASE}/card/{slug}.svg")
            assert res.status_code == status.HTTP_200_OK
            cards[slug] = set(re.findall(r"#[0-9A-Fa-f]{6}", res.text))

        # Paletas propias para las 3 base y distinta de la genérica.
        assert cards["navidad"] != cards["ano-nuevo"]
        assert cards["navidad"] != cards["cumpleanos"]
        assert cards["ano-nuevo"] != cards["cumpleanos"]
        assert cards[generica_slug] != cards["navidad"]
        assert cards[generica_slug] != cards["ano-nuevo"]
        assert cards[generica_slug] != cards["cumpleanos"]

    async def test_card_404_for_unknown_slug(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_catalog(db_session)
        response = await client.get(f"{BASE}/card/no-existe.svg")
        assert response.status_code == status.HTTP_404_NOT_FOUND

    async def test_card_404_for_inactive_celebration(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_celebration(
            db_session, slug="apagada", is_active=False
        )
        response = await client.get(f"{BASE}/card/apagada.svg")
        assert response.status_code == status.HTTP_404_NOT_FOUND

    async def test_card_url_is_absolute_without_trailing_slash(
        self, monkeypatch
    ):
        from app.services.greetings.greeting_card import card_url

        monkeypatch.setattr(settings, "backend_url", "https://api.example.com/")
        assert card_url("navidad") == (
            "https://api.example.com/api/v1/greetings/card/navidad.svg"
        )


# ── S8: tarjeta PNG y página share para WhatsApp ────────────────


class TestGreetingShareAndPng:
    async def test_png_is_public_1200x630(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_catalog(db_session)
        response = await client.get(f"{BASE}/card/navidad.png")

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["content-type"] == "image/png"
        body = response.content
        assert body[:8] == b"\x89PNG\r\n\x1a\n"
        width, height = struct.unpack(">II", body[16:24])
        assert (width, height) == (1200, 630)

    async def test_png_palettes_differ_per_celebration(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_catalog(db_session)
        navidad = (await client.get(f"{BASE}/card/navidad.png")).content
        ano_nuevo = (await client.get(f"{BASE}/card/ano-nuevo.png")).content
        assert navidad != ano_nuevo

    async def test_png_404_for_unknown_and_inactive(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_catalog(db_session)
        await seed_celebration(db_session, slug="apagada", is_active=False)

        assert (
            await client.get(f"{BASE}/card/no-existe.png")
        ).status_code == status.HTTP_404_NOT_FOUND
        assert (
            await client.get(f"{BASE}/card/apagada.png")
        ).status_code == status.HTTP_404_NOT_FOUND

    async def test_share_page_is_public_html_with_og_meta(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_catalog(db_session)
        response = await client.get(f"{BASE}/share/navidad")

        assert response.status_code == status.HTTP_200_OK
        assert response.headers["content-type"].startswith("text/html")
        html = response.text
        png = f"{settings.backend_url.rstrip('/')}/api/v1/greetings/card/navidad.png"
        assert 'property="og:title"' in html
        assert "¡Feliz Navidad!" in html
        assert 'property="og:description"' in html
        assert 'property="og:image"' in html
        assert png in html
        assert 'property="og:image:width" content="1200"' in html
        assert 'property="og:image:height" content="630"' in html
        assert 'name="twitter:card" content="summary_large_image"' in html
        # La imagen abre el PNG grande y la marca RINCOM.ES lleva al sitio.
        assert f'href="{png}"' in html
        assert 'href="https://www.rincom.es"' in html

    async def test_share_page_escapes_name_and_message(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_celebration(
            db_session,
            name="<b>X</b>",
            slug="especial",
            message='<img src=x onerror=alert(1)>',
        )
        response = await client.get(f"{BASE}/share/especial")

        assert response.status_code == status.HTTP_200_OK
        html = response.text
        assert "<b>X</b>" not in html
        assert "&lt;b&gt;X&lt;/b&gt;" in html
        assert "<img src=x" not in html

    async def test_share_page_404_for_unknown_and_inactive(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        await seed_catalog(db_session)
        await seed_celebration(db_session, slug="apagada", is_active=False)

        assert (
            await client.get(f"{BASE}/share/no-existe")
        ).status_code == status.HTTP_404_NOT_FOUND
        assert (
            await client.get(f"{BASE}/share/apagada")
        ).status_code == status.HTTP_404_NOT_FOUND
