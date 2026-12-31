"""
BirthdayNotifier — saludo automático de cumpleaños por fecha (S4).

Reglas de la feature holiday-greetings:

- S4/Automática por fecha: `notify_if_due(today=None)` busca usuarios
  ACTIVOS con email cuyo `birth_date` coincide en día/mes con `today`
  (por defecto el día en Europe/Madrid) y que no hayan sido saludados
  este año (`birthday_notified_at` nulo o de otro año calendario).
- Localiza la festividad `is_birthday=true` ACTIVA y envía la
  felicitación con `EmailService.send_greeting_email`.
- `birthday_notified_at` se registra SÓLO si Resend aceptó el correo: si
  el envío falla o se omite (fail-open), el usuario queda pendiente y se
  reintentará en el próximo chequeo.
- Idempotente en el mismo año: una vez marcado, ninguna otra llamada del
  año vuelve a enviar.
- Un fallo individual no aborta al resto ni tumba la API (el loop del
  lifespan lo envuelve además en try/except).
"""

import logging
from datetime import date, datetime, timezone
from typing import List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.celebration import Celebration
from app.models.user import User
from app.services.email.EmailService import EmailService

logger = logging.getLogger(__name__)

# Zona del saludo: el día del cumpleaños rige en España (S4).
MADRID_TZ = ZoneInfo("Europe/Madrid")


def madrid_today() -> date:
    """Fecha actual en Europe/Madrid (por defecto de `notify_if_due`)."""
    return datetime.now(MADRID_TZ).date()


class BirthdayNotifier:
    """SRP: decidir quién cumple años hoy, saludar y registrar el aviso."""

    def __init__(self, db: AsyncSession, email_service: Optional[EmailService] = None):
        self.db = db
        self.email_service = email_service or EmailService(db)

    async def notify_if_due(self, today: Optional[date] = None) -> int:
        """
        Envía la felicitación de cumpleaños a los usuarios que toca hoy.

        Args:
            today: fecha de referencia (los tests la fijan; en producción
                es el día actual en Europe/Madrid).

        Returns:
            Cantidad de felicitaciones que Resend aceptó en esta llamada.
        """
        day = today or madrid_today()

        celebration = await self._birthday_celebration()
        if celebration is None:
            logger.info(
                "Saludo de cumpleaños omitido: no hay festividad "
                "'is_birthday' activa en el catálogo"
            )
            return 0

        due_users = await self._due_users(day)
        if not due_users:
            return 0

        accepted = 0
        marked_at = datetime.now(MADRID_TZ)
        for user in due_users:
            try:
                sent = await self.email_service.send_greeting_email(user, celebration)
            except Exception as exc:  # noqa: BLE001 — un fallo no aborta al resto
                logger.error(
                    "Felicitación de cumpleaños falló para user %s: %s",
                    user.id,
                    exc,
                )
                continue
            if sent:
                # Marca sólo tras aceptación: preferimos repetir a perder un saludo.
                user.birthday_notified_at = marked_at
                accepted += 1

        if accepted:
            await self.db.commit()

        logger.info(
            "Saludo de cumpleaños %s: %s enviado(s) de %s candidato(s)",
            day.isoformat(),
            accepted,
            len(due_users),
        )
        return accepted

    async def _birthday_celebration(self) -> Optional[Celebration]:
        """Festividad de cumpleaños activa del catálogo."""
        result = await self.db.execute(
            select(Celebration)
            .where(
                Celebration.is_birthday.is_(True),
                Celebration.is_active.is_(True),
            )
            .order_by(Celebration.id.asc())
        )
        return result.scalars().first()

    async def _due_users(self, day: date) -> List[User]:
        """Usuarios activos con email que cumplen años hoy y aún no este año."""
        result = await self.db.execute(
            select(User).where(
                User.is_active.is_(True),
                User.birth_date.is_not(None),
            )
        )
        due: List[User] = []
        for user in result.scalars().all():
            if not (user.email or "").strip():
                continue
            if (user.birth_date.month, user.birth_date.day) != (day.month, day.day):
                continue
            if self._notified_this_year(user.birthday_notified_at, day):
                continue
            due.append(user)
        return due

    @staticmethod
    def _notified_this_year(notified_at: Optional[datetime], day: date) -> bool:
        """True si el aviso ya ocurrió en el año calendario de `day`.

        Se compara en Europe/Madrid: un aviso del 31-dic 23:30 UTC ya
        pertenece al año nuevo en Madrid y cuenta como aviso de ese año.
        """
        if notified_at is None:
            return False
        if notified_at.tzinfo is None:
            notified_at = notified_at.replace(tzinfo=timezone.utc)
        return notified_at.astimezone(MADRID_TZ).year == day.year
