"""
AuditService — escritura de eventos de auditoría (admin-audit-log, S2).

Responsabilidad única: materializar un `AuditEvent` en la MISMA sesión que
la acción auditada. Nunca confirma por sí solo: el commit lo hace la acción
(`UserRepository.update` / `MembershipService.commit`), de modo que una
acción fallida o denegada no deja evento y una exitosa escribe exactamente
uno en la misma transacción.
"""
import uuid
from inspect import isawaitable
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit_event import AuditEvent
from app.models.tenant import Tenant
from app.models.user import User


def _role_value(user: User) -> Optional[str]:
    """Rol como texto plano (User.role es un Enum)."""
    return getattr(user.role, "value", user.role)


class AuditService:
    """Registra acciones de administración en admin_audit_events."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def record_event(
        self,
        action: str,
        *,
        actor: Optional[User] = None,
        ip: Optional[str] = None,
        target_user: Optional[User] = None,
        target_tenant: Optional[Tenant] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> AuditEvent:
        """
        Agrega un AuditEvent a la sesión SIN commit (el commit es de la acción).

        - `actor=None` → campos de actor en NULL (llamada de sistema).
        - Si se pasa `target_tenant` manda ese; si falta y el usuario
          objetivo tiene `tenant_id`, se resuelve con un GET (snapshot).
        - `details` se copia y se le agregan los snapshots de target/tenant.
        """
        tenant = target_tenant
        if tenant is None and target_user is not None and target_user.tenant_id:
            tenant = await self.db.get(Tenant, target_user.tenant_id)

        merged: Dict[str, Any] = dict(details or {})
        if target_user is not None:
            merged["target_user_id"] = target_user.id
            merged["target_user_email"] = target_user.email
        if tenant is not None:
            merged["target_tenant_id"] = tenant.id
            merged["target_tenant_slug"] = tenant.slug

        event = AuditEvent(
            id=str(uuid.uuid4()),
            actor_user_id=actor.id if actor is not None else None,
            actor_email=actor.email if actor is not None else None,
            actor_role=_role_value(actor) if actor is not None else None,
            action=action,
            target_user_id=target_user.id if target_user is not None else None,
            target_user_email=target_user.email if target_user is not None else None,
            target_tenant_id=tenant.id if tenant is not None else None,
            target_tenant_slug=tenant.slug if tenant is not None else None,
            details=merged,
            ip=ip,
        )
        # AsyncSession.add es síncrono; la suite unitaria mockea db con
        # AsyncMock, cuyo add devuelve una corrutina (hay que esperarla).
        result = self.db.add(event)
        if isawaitable(result):
            await result
        return event
