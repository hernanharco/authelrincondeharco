"""
Schemas Pydantic para el log de auditoría de administración (admin-audit-log, S3).

GET /api/v1/audit/events devuelve AuditEventList: la página (`items`) con
las 12 columnas de admin_audit_events y `total` = filas que cumplen el
filtro (sin paginar). No expone datos sensibles: solo el snapshot ya
almacenado (emails de actor/objetivo, IP del admin).
"""
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


# --- RESPUESTAS ---


class AuditEventOut(BaseModel):
    """Una fila de admin_audit_events (GET /audit/events)."""

    id: str
    created_at: datetime
    actor_user_id: Optional[int] = None
    actor_email: Optional[str] = None
    actor_role: Optional[str] = None
    action: str
    target_user_id: Optional[int] = None
    target_user_email: Optional[str] = None
    target_tenant_id: Optional[str] = None
    target_tenant_slug: Optional[str] = None
    details: Optional[dict[str, Any]] = None
    ip: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class AuditEventList(BaseModel):
    """Página de eventos: `total` cuenta TODAS las filas que cumplen el filtro."""

    items: list[AuditEventOut]
    total: int
