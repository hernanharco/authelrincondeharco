"""
MembershipService — creación de membresías usuario↔tenant.

Responsabilidad única: vincular un usuario con el tenant de su origen
cuando su cuenta se activa (aprobación). El link se deduce de
`users.origin` contra `tenants.slug` (case-insensitive, tenant activo).

Decisiones de la feature approval-tenant-membership (odd/tasks/):
- Rol de membresía automática: `USER` (ascender a ADMIN a mano si es dueño).
- Idempotente: nunca duplica una membresía existente (uq_user_tenant).
- Si `origin` no matchea ningún tenant, NO falla la aprobación: devuelve
  None y el usuario queda pendiente de asignación manual (S5).
"""
import uuid
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Tenant
from app.models.user import User
from app.models.user_tenant import UserTenant
from app.schemas.user_tenant import UserTenantResponse as MembershipResponse
from app.services.audit.AuditService import AuditService

# Rol de la membresía creada automáticamente al aprobar (decisión L3 del doc).
DEFAULT_MEMBERSHIP_ROLE = "USER"


class MembershipService:
    """Servicio dedicado a la tabla N:M `user_tenants`."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.audit_service = AuditService(db)

    async def assign_by_origin(self, user: User) -> Optional[UserTenant]:
        """
        Crea (o devuelve si ya existe) la membresía del usuario en el tenant
        activo cuyo slug coincide con su origin, con rol USER.

        Devuelve la membresía creada/existente, o None cuando no hay match
        (sin origin, sin tenant, o tenant inactivo) — nunca lanza.
        """
        if not user.origin or user.id is None:
            return None

        # Slug único + case-insensitive (origin viene del host del sitio,
        # p. ej. "riderdefensa"; slug "riderdefensa").
        result = await self.db.execute(
            select(Tenant).where(
                func.lower(Tenant.slug) == user.origin.lower(),
                Tenant.is_active.is_(True),
            )
        )
        tenant = result.scalar_one_or_none()
        if tenant is None:
            return None

        # Idempotencia: la membresía puede existir ya (re-aprobación).
        result = await self.db.execute(
            select(UserTenant).where(
                UserTenant.user_id == user.id,
                UserTenant.tenant_id == tenant.id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            return existing

        membership = UserTenant(
            id=str(uuid.uuid4()),
            user_id=user.id,
            tenant_id=tenant.id,
            role=DEFAULT_MEMBERSHIP_ROLE,
        )
        self.db.add(membership)
        await self.db.commit()
        await self.db.refresh(membership)
        return membership

    # ── Asignación manual (S3) ───────────────────────────────────

    @staticmethod
    def _response(membership: UserTenant) -> MembershipResponse:
        """Snapshot plano de la membresía — seguro incluso tras el delete."""
        return MembershipResponse(
            id=membership.id,
            user_id=str(membership.user_id),
            tenant_id=membership.tenant_id,
            role=membership.role,
            created_at=membership.created_at,
        )

    async def add_member(
        self,
        tenant_id: str,
        user_id: int,
        role: str = "USER",
        *,
        actor: Optional[User] = None,
        ip: Optional[str] = None,
    ) -> MembershipResponse:
        """
        Alta manual de membresía (respaldo cuando origin no matchea slug).

        Idempotente: si ya es miembro, devuelve la membresía existente sin
        tocar su rol (y sin evento de auditoría: no hubo cambio). 404 si el
        tenant o el usuario no existen.

        `actor`/`ip` (admin autenticado) alimentan el evento de auditoría;
        sin actor (llamada interna) el evento queda como sistema (NULL).
        """
        tenant = await self.db.get(Tenant, tenant_id)
        if tenant is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tenant no encontrado",
            )

        user = await self.db.get(User, user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Usuario no encontrado",
            )

        result = await self.db.execute(
            select(UserTenant).where(
                UserTenant.user_id == user_id,
                UserTenant.tenant_id == tenant_id,
            )
        )
        existing = result.scalar_one_or_none()
        if existing is not None:
            response = self._response(existing)
            response.tenant_slug = tenant.slug
            response.tenant_name = tenant.name
            return response

        membership = UserTenant(
            id=str(uuid.uuid4()),
            user_id=user_id,
            tenant_id=tenant_id,
            role=role,
        )
        self.db.add(membership)
        # Evento en la MISMA transacción que el alta (S2): si el commit
        # falla no queda evento; si la validación de arriba falló, nunca
        # se llega acá.
        await self.audit_service.record_event(
            "membership.add",
            actor=actor,
            ip=ip,
            target_user=user,
            target_tenant=tenant,
            details={"from": None, "to": role},
        )
        await self.db.commit()
        await self.db.refresh(membership)
        response = self._response(membership)
        response.tenant_slug = tenant.slug
        response.tenant_name = tenant.name
        return response

    async def remove_member(
        self,
        tenant_id: str,
        user_id: int,
        *,
        actor: Optional[User] = None,
        ip: Optional[str] = None,
    ) -> MembershipResponse:
        """
        Baja de membresía: solo la fila de user_tenants (no borra el usuario).
        404 si no hay tal membresía.

        `actor`/`ip` alimentan el evento de auditoría; sin actor (llamada
        interna) el evento queda como sistema (NULL).
        """
        result = await self.db.execute(
            select(UserTenant).where(
                UserTenant.user_id == user_id,
                UserTenant.tenant_id == tenant_id,
            )
        )
        membership = result.scalar_one_or_none()
        if membership is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El usuario no es miembro de este tenant",
            )

        # Snapshot antes de borrar: tras delete+commit el objeto queda
        # fuera de sesión (acceso a atributos → ObjectDeletedError).
        response = self._response(membership)
        user = await self.db.get(User, user_id)
        tenant = await self.db.get(Tenant, tenant_id)
        # Evento en la MISMA transacción que la baja (S2): si el delete o
        # el commit fallan no queda evento; si la validación falló, nunca
        # se llega acá.
        await self.audit_service.record_event(
            "membership.remove",
            actor=actor,
            ip=ip,
            target_user=user,
            target_tenant=tenant,
            details={"from": membership.role, "to": None},
        )
        await self.db.delete(membership)
        await self.db.commit()
        return response
