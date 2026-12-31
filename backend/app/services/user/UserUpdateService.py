"""
Servicio de Actualización de Usuarios - Principio de Responsabilidad Única
"""

from typing import Dict, Any, Optional
from datetime import datetime, timezone
import logging

from fastapi import HTTPException, status
from sqlalchemy import update
from sqlalchemy.sql import func
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.user import User
from app.models.user_session import UserSession
from app.types.enums import UserRole, UserStatus
from app.core.security import get_password_hash
from app.interfaces.user.IUserRepository import IUserRepository
from app.services.audit.AuditService import AuditService
from app.services.membership.MembershipService import MembershipService
from app.services.user.UserValidationService import UserValidationService
from app.services.email.EmailService import EmailService

logger = logging.getLogger(__name__)


class UserUpdateService:
    """
    Servicio dedicado a operaciones de actualización de usuarios.
    SRP: Única responsabilidad = modificar datos de usuarios.
    """

    def __init__(
        self,
        db: AsyncSession,
        user_repository: IUserRepository,
        membership_service: Optional[MembershipService] = None,
        email_service: Optional[EmailService] = None,
    ):
        self.db = db
        self.user_repository = user_repository
        # Inyectable para tests unitarios sin BD (la suite de servicios
        # mockea db con AsyncMock); por defecto el real sobre la sesión.
        self.membership_service = membership_service or MembershipService(db)
        self.email_service = email_service or EmailService(db)
        self.audit_service = AuditService(db)

    async def update_user(
        self, user_id: int, update_data: Dict[str, Any], current_user: User
    ) -> User:
        """
        Actualiza un usuario existente con validaciones.
        """
        user = await self.user_repository.get_by_id(user_id)
        UserValidationService.validate_user_exists(user)

        UserValidationService.validate_permission_to_update(current_user, user_id)

        # Filtrar campos sensibles si no es admin
        update_data = UserValidationService.filter_sensitive_fields(
            update_data, current_user
        )

        # Validar rol si se está cambiando
        if "role" in update_data:
            UserValidationService.validate_role_assignment(
                current_user, update_data["role"]
            )

        # Hashear contraseña si se está actualizando
        if "password" in update_data:
            update_data["password_hash"] = get_password_hash(
                update_data.pop("password")
            )

        return await self.user_repository.update(user_id, update_data)

    async def update_user_role(
        self,
        user_id: int,
        new_role: UserRole,
        current_user: User,
        *,
        actor: Optional[User] = None,
        ip: Optional[str] = None,
    ) -> User:
        """
        Actualiza el rol de un usuario con validaciones.

        `actor`/`ip` (admin autenticado, resuelto en el endpoint) alimentan
        el evento de auditoría; sin actor (llamada interna) el evento queda
        como sistema (NULL).
        """
        UserValidationService.validate_self_role_change(current_user, user_id)

        user = await self.user_repository.get_by_id(user_id)
        UserValidationService.validate_user_exists(user)

        UserValidationService.validate_role_assignment(current_user, new_role)

        # Actualizar rol y estado
        update_data = {"role": new_role}

        # Si se asigna un rol válido, activar la cuenta automáticamente
        if new_role != UserRole.NONE:
            update_data.update({"status": UserStatus.ACTIVE, "is_active": True})

        # Evento en la MISMA transacción que el cambio (S2): si el commit
        # falla no queda evento; si una validación de arriba falló (403/404)
        # nunca se llega acá.
        await self.audit_service.record_event(
            "user.role",
            actor=actor,
            ip=ip,
            target_user=user,
            details={"from": user.role.value, "to": new_role.value},
        )

        updated = await self.user_repository.update(user_id, update_data)

        # Mismo criterio que update_user_status (S1): al activar, vincular
        # al tenant de su origin.
        if new_role != UserRole.NONE and updated is not None:
            await self.membership_service.assign_by_origin(updated)

        return updated

    async def _revoke_active_sessions(self, user_id: int) -> None:
        """Revoca todas las sesiones activas del usuario (S2, revoke-sessions).

        Solo las vigentes (`revoked_at IS NULL` y `expires_at > now()`).
        Se ejecuta ANTES de `user_repository.update` (que hace commit) para
        que el UPDATE de sesiones, el cambio de usuario y el evento de
        auditoría viajen en la MISMA transacción. Desbloquear o reactivar
        NO resucita nada: hay que loguearse de nuevo.
        """
        await self.db.execute(
            update(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > datetime.now(timezone.utc),
            )
            .values(revoked_at=func.now())
        )

    async def update_user_status(
        self,
        user_id: int,
        new_status: UserStatus,
        current_user: User,
        *,
        actor: Optional[User] = None,
        ip: Optional[str] = None,
    ) -> User:
        """
        Actualiza el estado de un usuario.

        `actor`/`ip` (admin autenticado, resuelto en el endpoint) alimentan
        el evento de auditoría; sin actor (llamada interna) el evento queda
        como sistema (NULL).
        """
        user = await self.user_repository.get_by_id(user_id)
        UserValidationService.validate_user_exists(user)

        UserValidationService.validate_admin_permission(
            current_user, "cambiar el estado de usuarios"
        )

        previous_status = user.status

        # Actualiza ambos campos: status y is_active
        update_data = {
            "status": new_status,
            "is_active": new_status == UserStatus.ACTIVE,
        }

        # Evento en la MISMA transacción que el cambio (S2): si el commit
        # falla no queda evento; si una validación de arriba falló (403/404)
        # nunca se llega acá.
        await self.audit_service.record_event(
            "user.status",
            actor=actor,
            ip=ip,
            target_user=user,
            details={"from": previous_status.value, "to": new_status.value},
        )

        # Revocación de sesiones (S2): solo al salir de ACTIVE. Reactivar
        # no resucita las sesiones revocadas (hay que volver a loguearse).
        if new_status != UserStatus.ACTIVE:
            await self._revoke_active_sessions(user_id)

        updated = await self.user_repository.update(user_id, update_data)

        # Aprobación (S1): al activar, vincular al tenant de su origin.
        # Si origin no matchea ningún tenant, no falla (S5): queda para
        # asignación manual.
        if new_status == UserStatus.ACTIVE and updated is not None:
            await self.membership_service.assign_by_origin(updated)

            # Correo de aprobación (feature approval-email): solo en la
            # transición → ACTIVE (botón Aprobar/Re-aprobar), nunca en
            # ACTIVE repetido. Fail-open: un fallo de envío no rompe la
            # aprobación, solo se loguea.
            if previous_status != UserStatus.ACTIVE:
                try:
                    await self.email_service.send_approval_email(updated)
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "No se pudo enviar el correo de aprobación "
                        "al user %s: %s",
                        user_id,
                        exc,
                    )

        return updated

    async def update_user_lock(
        self,
        user_id: int,
        is_locked: bool,
        current_user: User,
        *,
        actor: Optional[User] = None,
        ip: Optional[str] = None,
    ) -> User:
        """
        Bloquea o desbloquea un usuario.

        `actor`/`ip` (admin autenticado, resuelto en el endpoint) alimentan
        el evento de auditoría; sin actor (llamada interna) el evento queda
        como sistema (NULL).
        """
        user = await self.user_repository.get_by_id(user_id)
        UserValidationService.validate_user_exists(user)

        UserValidationService.validate_admin_permission(
            current_user, "bloquear usuarios"
        )

        # Evento en la MISMA transacción que el cambio (S2): si el commit
        # falla no queda evento; si una validación de arriba falló (403/404)
        # nunca se llega acá.
        action = "user.lock" if is_locked else "user.unlock"
        await self.audit_service.record_event(
            action,
            actor=actor,
            ip=ip,
            target_user=user,
            details={"from": user.is_locked, "to": is_locked},
        )

        # Revocación de sesiones (S2): solo al bloquear. Desbloquear NO
        # resucita las sesiones revocadas (hay que volver a loguearse).
        if is_locked:
            await self._revoke_active_sessions(user_id)

        return await self.user_repository.update(user_id, {"is_locked": is_locked})

    async def update_user_notes(
        self, user_id: int, notes: str, current_user: User
    ) -> User:
        """
        Actualiza las notas de un usuario.
        """
        user = await self.user_repository.get_by_id(user_id)
        UserValidationService.validate_user_exists(user)

        UserValidationService.validate_admin_permission(
            current_user, "editar notas de usuarios"
        )

        return await self.user_repository.update(user_id, {"notes": notes})

    async def update_user_profile(
        self, user_id: int, profile_data: Dict[str, Any], current_user: User
    ) -> User:
        """
        Actualiza datos del perfil de un usuario (campos no sensibles).
        """
        user = await self.user_repository.get_by_id(user_id)
        UserValidationService.validate_user_exists(user)

        UserValidationService.validate_permission_to_update(current_user, user_id)

        # Solo permitir campos de perfil no sensibles
        # NOTA: CompanyProfile (Fase 2) tendrá empresa, CIF, dirección, IBAN, etc.
        # `birth_date` viaja en ProfileUpdate/UserResponse (S4, holiday-greetings).
        allowed_fields = ["avatar_url", "birth_date"]
        filtered_data = {k: v for k, v in profile_data.items() if k in allowed_fields}

        return await self.user_repository.update(user_id, filtered_data)

    async def reset_user_password(
        self, user_id: int, new_password: str, current_user: User
    ) -> User:
        """
        Resetea la contraseña de un usuario.
        """
        user = await self.user_repository.get_by_id(user_id)
        UserValidationService.validate_user_exists(user)

        UserValidationService.validate_admin_permission(
            current_user, "resetear contraseñas"
        )

        password_hash = get_password_hash(new_password)

        update_data = {
            "password_hash": password_hash,
            "failed_login_attempts": 0,
            "is_locked": False,
        }

        return await self.user_repository.update(user_id, update_data)

    def prepare_password_hash(self, user_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Transforma 'password' → 'password_hash' hasheado con bcrypt.
        SRP: toda manipulación de credenciales vive en este servicio.
        """
        if "password" in user_data:
            user_data["password_hash"] = get_password_hash(user_data.pop("password"))
        return user_data

    async def bulk_update_users(
        self, user_ids: list[int], update_data: Dict[str, Any], current_user: User
    ) -> list[User]:
        """
        Actualiza múltiples usuarios en lote.
        """
        UserValidationService.validate_admin_permission(
            current_user, "actualizar usuarios en lote"
        )

        # Filtrar campos sensibles
        update_data = UserValidationService.filter_sensitive_fields(
            update_data, current_user
        )

        updated_users = []
        for user_id in user_ids:
            try:
                user = await self.user_repository.get_by_id(user_id)
                if user:
                    updated_user = await self.user_repository.update(
                        user_id, update_data
                    )
                    updated_users.append(updated_user)
                    # Criterio de aprobación unificado (S1): si el bulk
                    # activa la cuenta, vincular al tenant de su origin.
                    if (
                        update_data.get("status") == UserStatus.ACTIVE
                        and updated_user is not None
                    ):
                        await self.membership_service.assign_by_origin(
                            updated_user
                        )
            except Exception as e:
                # Log error pero continuar con otros usuarios
                print(f"Error updating user {user_id}: {e}")

        return updated_users
