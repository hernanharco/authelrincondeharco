"""
Endpoints de auditoría de administración (admin-audit-log, S3).

GET /audit/events — LECTURA solo admin (`get_current_admin_user`):
filtros opcionales sobre las columnas de `admin_audit_events`, paginación
`limit` (default 50, máx 200 — por encima se RECHAZA con 422, sin recorte
silencioso) / `offset` (>= 0), orden `created_at desc, id desc`.
Devuelve `{ items, total }` con `total` = todas las filas que cumplen.
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_current_admin_user
from app.db.session import get_db
from app.models.user import User
from app.repositories.audit.AuditRepository import AuditRepository
from app.schemas.audit import AuditEventList, AuditEventOut

router = APIRouter()


@router.get("/events", response_model=AuditEventList)
async def list_audit_events(
    tenant_id: Optional[str] = Query(None, description="Tenant objetivo"),
    user_id: Optional[int] = Query(
        None, description="Usuario afectado (target_user_id)"
    ),
    action: Optional[str] = Query(None, description="Acción exacta (p.ej. user.status)"),
    from_: Optional[datetime] = Query(
        None,
        alias="from",
        description="created_at >= (ISO 8601, inclusivo; sin offset = UTC)",
    ),
    to: Optional[datetime] = Query(
        None,
        description="created_at <= (ISO 8601, inclusivo; sin offset = UTC)",
    ),
    limit: int = Query(50, ge=1, le=200, description="Tamaño de página (máx 200)"),
    offset: int = Query(0, ge=0, description="Desplazamiento de página"),
    current_user: User = Depends(get_current_admin_user),
    db: AsyncSession = Depends(get_db),
):
    """Lista eventos de auditoría del panel (solo admin)."""
    items, total = await AuditRepository(db).list_events(
        tenant_id=tenant_id,
        user_id=user_id,
        action=action,
        from_=from_,
        to=to,
        limit=limit,
        offset=offset,
    )
    return AuditEventList(
        items=[AuditEventOut.model_validate(item) for item in items],
        total=total,
    )
