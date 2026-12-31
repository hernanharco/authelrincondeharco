"""
Catálogo de festividades (holiday-greetings, S1).

SRP: altas, listado y búsquedas del catálogo administrable. El slug se
genera desde el nombre (sin acentos, minúsculas, separado por guiones) y
se garantiza único con un sufijo numérico, de modo que repetir un nombre
nunca falla ni pisa una fila existente.
"""
import re
import unicodedata
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.celebration import Celebration
from app.schemas.celebration import CelebrationCreate

# Largo máximo de la columna `slug` (String(100)).
SLUG_MAX = 100

# Slug de respaldo cuando el nombre no aporta caracteres alfanuméricos.
EMPTY_SLUG_FALLBACK = "festejo"


def slugify(name: str) -> str:
    """Slug desde el nombre: NFKD → ASCII, minúsculas, `[^a-z0-9]+` → `-`.

    "Año Nuevo" → "ano-nuevo" (coincide con el slug del seed).
    """
    normalized = unicodedata.normalize("NFKD", name)
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    slug = slug[:SLUG_MAX].rstrip("-")
    return slug or EMPTY_SLUG_FALLBACK


async def unique_slug(db: AsyncSession, base: str) -> str:
    """Slug libre: base, o base-2, base-3… hasta que no exista en la BD."""
    candidate = base[:SLUG_MAX]
    suffix = 2
    while True:
        result = await db.execute(
            select(Celebration.id).where(Celebration.slug == candidate)
        )
        if result.scalar_one_or_none() is None:
            return candidate
        tail = f"-{suffix}"
        candidate = base[: SLUG_MAX - len(tail)].rstrip("-") + tail
        suffix += 1


async def list_celebrations(db: AsyncSession) -> List[Celebration]:
    """Catálogo completo en orden de alta (incluye inactivas)."""
    result = await db.execute(select(Celebration).order_by(Celebration.id.asc()))
    return list(result.scalars().all())


async def get_by_id(db: AsyncSession, celebration_id: int) -> Optional[Celebration]:
    result = await db.execute(
        select(Celebration).where(Celebration.id == celebration_id)
    )
    return result.scalar_one_or_none()


async def get_active_by_slug(db: AsyncSession, slug: str) -> Optional[Celebration]:
    """Festividad activa por slug (la tarjeta sólo sirve activas)."""
    result = await db.execute(
        select(Celebration).where(
            Celebration.slug == slug,
            Celebration.is_active.is_(True),
        )
    )
    return result.scalar_one_or_none()


async def create_celebration(
    db: AsyncSession, data: CelebrationCreate
) -> Celebration:
    """Alta de una festividad ordinaria (`is_birthday=false`, activa).

    El slug se genera desde el nombre y es único en el catálogo.
    """
    slug = await unique_slug(db, slugify(data.name))
    celebration = Celebration(
        name=data.name,
        slug=slug,
        month=data.month,
        day=data.day,
        message=data.message,
        is_birthday=False,
        is_active=True,
    )
    db.add(celebration)
    await db.commit()
    await db.refresh(celebration)
    return celebration
