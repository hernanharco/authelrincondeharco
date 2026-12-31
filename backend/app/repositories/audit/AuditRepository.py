"""
AuditRepository — lectura de `admin_audit_events` (admin-audit-log, S3).

Responsabilidad única: construir la consulta de listado del panel con los
filtros del endpoint (tenant, usuario objetivo, acción, rango de fechas)
y devolver la página junto al total de filas que cumplen el filtro.
Solo lectura: nunca escribe ni confirma.
"""
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_event import AuditEvent


def _as_utc(value: datetime) -> datetime:
    """Normaliza el filtro temporal: naive = UTC (asume el emisor ISO sin offset)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class AuditRepository:
    """Consulta paginada de eventos de auditoría."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_events(
        self,
        *,
        tenant_id: Optional[str] = None,
        user_id: Optional[int] = None,
        action: Optional[str] = None,
        from_: Optional[datetime] = None,
        to: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Tuple[List[AuditEvent], int]:
        """
        Devuelve `(items, total)`.

        - `user_id` filtra `target_user_id` (el afectado, no el actor).
        - `from_`/`to` son INCLUSIVOS sobre `created_at`.
        - Orden `created_at DESC, id DESC` (desempate estable).
        - `total` cuenta TODAS las filas que cumplen, sin paginar.
        """
        conditions = []
        if tenant_id is not None:
            conditions.append(AuditEvent.target_tenant_id == tenant_id)
        if user_id is not None:
            conditions.append(AuditEvent.target_user_id == user_id)
        if action is not None:
            conditions.append(AuditEvent.action == action)
        if from_ is not None:
            conditions.append(AuditEvent.created_at >= _as_utc(from_))
        if to is not None:
            conditions.append(AuditEvent.created_at <= _as_utc(to))

        count_stmt = select(func.count()).select_from(AuditEvent)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
        total = (await self.db.execute(count_stmt)).scalar_one()

        stmt = (
            select(AuditEvent)
            .where(*conditions)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = list((await self.db.execute(stmt)).scalars().all())
        return items, total
