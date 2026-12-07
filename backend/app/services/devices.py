"""
Servicio de credenciales de dispositivo (T3a, S10/S11/S12).

Emite el secreto (una sola vez), acuña el JWT de dispositivo sin rotar
nunca ese secreto y lo revoca por fila. El minting del data token sigue
siendo responsabilidad del endpoint existente /auth/data-token: aquí solo
se construye el hub-sin-sid que lo habilita.
"""

import hashlib
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.interfaces.auth.ITokenService import ITokenService
from app.models.device_credential import DeviceCredential
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.device_credential import DeviceCredentialRepository

# ── Vida de la credencial ───────────────────────────────────────
# `app/core/config.py` queda fuera de las superficies de edición de esta
# tarea (mismo criterio que DATA_TOKEN_EXPIRE_SECONDS en data_token.py):
# el TTL vive aquí como constante de módulo, con patrón env→valor.
# 90 días desde la creación; la emisión de tokens NO lo extiende.
DEVICE_CREDENTIAL_EXPIRE_SECONDS: int = int(
    os.getenv("DEVICE_CREDENTIAL_EXPIRE_SECONDS", str(7776000))
)


def hash_secret(secret: str) -> str:
    """SHA-256 hex del secreto — única forma en que se persiste."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _aware(value: datetime) -> datetime:
    """Normaliza datetimes naive (SQLite) a UTC para compararlos."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class DeviceService:
    """Emisión, minting y revocación de credenciales de dispositivo."""

    def __init__(
        self,
        db: AsyncSession,
        repository: DeviceCredentialRepository,
        token_service: ITokenService,
    ) -> None:
        self.db = db
        self.repository = repository
        self.token_service = token_service

    async def issue_credential(
        self,
        *,
        user_id: int,
        tenant_id: Optional[str],
        label: Optional[str],
    ) -> Tuple[DeviceCredential, str, datetime]:
        """Crea la fila y devuelve (fila, secreto en claro, expiración).

        El secreto se genera aquí y NUNCA vuelve a existir fuera de la
        respuesta HTTP: en BD solo queda su hash.
        """
        # El claim tenant viaja en el hub JWT; si la fila del tenant ya no
        # existe, se emite sin tenant en vez de romper con una FK colgante.
        if tenant_id is not None and await self.db.get(Tenant, tenant_id) is None:
            tenant_id = None

        secret = secrets.token_urlsafe(42)  # 56 chars ≈ 256 bits de entropía
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=DEVICE_CREDENTIAL_EXPIRE_SECONDS)
        clean_label = label.strip() if label else None
        row = DeviceCredential(
            id=str(uuid.uuid4()),
            user_id=user_id,
            tenant_id=tenant_id,
            label=clean_label or None,
            secret_hash=hash_secret(secret),
            expires_at=expires_at,
        )
        await self.repository.add(row)
        return row, secret, expires_at

    async def mint_device_token(
        self, secret: str
    ) -> Optional[Tuple[str, datetime]]:
        """Canjea el secreto por un JWT `type:"device"` (RS256) vigente.

        NO rota el secreto: dos tenedores no se revocan mutuamente y la
        sesión del navegador queda intacta. Cualquier fallo → None (401).
        """
        row = await self.repository.get_by_secret_hash(hash_secret(secret))
        if row is None or row.revoked_at is not None:
            return None
        if _aware(row.expires_at) <= datetime.now(timezone.utc):
            return None

        user = await self.db.get(User, row.user_id)
        if user is None or not user.is_active:
            return None

        # Mismos claims que el hub del navegador, menos `sid`: el token de
        # dispositivo no pertenece a ninguna sesión familiar de browser.
        claims: dict[str, object] = {
            "sub": str(user.id),
            "username": user.username,
            "email": user.email,
            "role": user.role.value,
            "type": "device",
        }
        if row.tenant_id:
            tenant = await self.db.get(Tenant, row.tenant_id)
            claims["tenant"] = {
                "id": row.tenant_id,
                "slug": tenant.slug if tenant is not None else None,
                "name": tenant.name if tenant is not None else None,
            }

        await self.repository.update_last_seen(row.id)
        return await self.token_service.create_access_token(claims)

    async def revoke_credential(
        self, user_id: int, device_id: str
    ) -> bool:
        """Revoca la fila si es del usuario. False → 404 (no se filtra).

        Idempotente: una credencial ya revocada sigue respondiendo True.
        """
        row = await self.repository.get(device_id)
        if row is None or row.user_id != user_id:
            return False
        if row.revoked_at is None:
            row.revoked_at = datetime.now(timezone.utc)
            await self.repository.save(row)
        return True
