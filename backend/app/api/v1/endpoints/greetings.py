"""
Endpoints de felicitaciones (holiday-greetings, S1-S3).

- GET  /greetings/celebrations        — catálogo (admin).
- POST /greetings/celebrations        — alta (admin, 201, slug único).
- POST /greetings/celebrations/{id}/send — broadcast por correo (admin;
  404 si no existe, 400 si es la de cumpleaños; {total,sent,skipped,failed}).
- GET  /greetings/card/{slug}.svg     — tarjeta SVG pública para clientes
  de correo (200 image/svg+xml; charset=utf-8, 404 si no existe o inactiva).
- GET  /greetings/card/{slug}.png     — tarjeta PNG 1200x630 pública (S8:
  imagen del preview de WhatsApp; 404 si no existe o inactiva).
- GET  /greetings/share/{slug}        — página HTML pública con meta OG/
  Twitter para la miniatura de WhatsApp (S8); 404 si no existe o inactiva.

La validación del body (mes 1-12, día 1-31) ocurre en el schema ANTES de
entrar al endpoint: un body inválido responde 422 sin escribir nada.
"""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_admin_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.celebration import (
    BroadcastResult,
    CelebrationCreate,
    CelebrationOut,
)
from app.services.greetings import catalog
from app.services.greetings.broadcast import broadcast_celebration
from app.services.greetings.greeting_card import (
    greeting_card_png_bytes,
    greeting_card_svg,
    greeting_share_html,
)

router = APIRouter()


@router.get("/celebrations", response_model=list[CelebrationOut])
async def list_celebrations(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """Lista el catálogo completo de festividades (sólo admin)."""
    return await catalog.list_celebrations(db)


@router.post(
    "/celebrations",
    response_model=CelebrationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_celebration(
    body: CelebrationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """Crea una festividad ordinaria con slug único desde el nombre (201)."""
    return await catalog.create_celebration(db, body)


@router.post(
    "/celebrations/{celebration_id}/send",
    response_model=BroadcastResult,
)
async def send_celebration(
    celebration_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """Envía la felicitación a todos los usuarios activos (sólo admin).

    404 si la festividad no existe; 400 si es la de cumpleaños (esa se
    saluda automáticamente por fecha, S4). El fallo de un usuario no
    aborta al resto.
    """
    celebration = await catalog.get_by_id(db, celebration_id)
    if celebration is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Festividad no encontrada",
        )
    if celebration.is_birthday:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La festividad de cumpleaños se envía automáticamente por fecha",
        )

    stats = await broadcast_celebration(db, celebration)
    return BroadcastResult(**stats)


@router.get("/card/{slug}.svg")
async def greeting_card(
    slug: str,
    db: AsyncSession = Depends(get_db),
):
    """Tarjeta SVG pública de la festividad (sin auth, para el correo).

    404 si el slug no existe o la festividad está inactiva.
    """
    celebration = await catalog.get_active_by_slug(db, slug)
    if celebration is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tarjeta no encontrada",
        )

    svg = greeting_card_svg(celebration.name, celebration.slug, celebration.message)
    return Response(
        content=svg,
        media_type="image/svg+xml; charset=utf-8",
    )


@router.get("/card/{slug}.png")
async def greeting_card_png(
    slug: str,
    db: AsyncSession = Depends(get_db),
):
    """Tarjeta PNG pública (S8): imagen del preview de WhatsApp."""
    celebration = await catalog.get_active_by_slug(db, slug)
    if celebration is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tarjeta no encontrada",
        )

    png = greeting_card_png_bytes(
        celebration.name, celebration.slug, celebration.message or ""
    )
    return Response(content=png, media_type="image/png")


@router.get("/share/{slug}", response_class=HTMLResponse)
async def greeting_share(
    slug: str,
    db: AsyncSession = Depends(get_db),
):
    """Página HTML pública con meta OG/Twitter para la miniatura de WhatsApp (S8)."""
    celebration = await catalog.get_active_by_slug(db, slug)
    if celebration is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Felicitación no encontrada",
        )

    html = greeting_share_html(
        celebration.name, celebration.slug, celebration.message or ""
    )
    return HTMLResponse(content=html)
