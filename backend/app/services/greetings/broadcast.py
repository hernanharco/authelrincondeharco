"""
Broadcast de una festividad por correo (holiday-greetings, S3).

`POST /greetings/celebrations/{id}/send` envía la felicitación a todos los
usuarios `is_active=true` y responde `{total, sent, skipped, failed}`:

- `total` = usuarios activos del sistema.
- `sent` = aceptados por Resend.
- `skipped` = omitidos: sin email (o fail-open sin RESEND_API_KEY).
- `failed` = excepción individual (`httpx.HTTPError` u otra).

El fallo de un usuario nunca aborta al resto: se loguea y se sigue.
Invariante: sent + skipped + failed == total.
"""
import logging
from typing import Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.celebration import Celebration
from app.models.user import User
from app.services.email.EmailService import EmailService

logger = logging.getLogger(__name__)


async def broadcast_celebration(
    db: AsyncSession,
    celebration: Celebration,
    email_service: Optional[EmailService] = None,
) -> Dict[str, int]:
    """Envía la felicitación a todos los usuarios activos.

    Returns:
        Contadores `{total, sent, skipped, failed}`.
    """
    service = email_service or EmailService(db)

    result = await db.execute(select(User).where(User.is_active.is_(True)))
    users = list(result.scalars().all())

    stats: Dict[str, int] = {
        "total": len(users),
        "sent": 0,
        "skipped": 0,
        "failed": 0,
    }

    for user in users:
        if not (user.email or "").strip():
            stats["skipped"] += 1
            continue
        try:
            accepted = await service.send_greeting_email(user, celebration)
        except Exception as exc:  # noqa: BLE001 — un fallo no aborta al resto
            stats["failed"] += 1
            logger.error(
                "Felicitación '%s' falló para user %s: %s",
                celebration.slug,
                user.id,
                exc,
            )
            continue
        stats["sent" if accepted else "skipped"] += 1

    logger.info(
        "Broadcast '%s': total=%s sent=%s skipped=%s failed=%s",
        celebration.slug,
        stats["total"],
        stats["sent"],
        stats["skipped"],
        stats["failed"],
    )
    return stats
