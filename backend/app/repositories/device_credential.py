"""
Repositorio de DeviceCredential — acceso a datos de las credenciales
de dispositivo (T3a, S10). Sin reglas de negocio: solo SELECT/INSERT/UPDATE.
"""

from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.models.device_credential import DeviceCredential


class DeviceCredentialRepository:
    """CRUD básico de device_credentials sobre una sesión async."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def add(self, row: DeviceCredential) -> None:
        """Inserta la fila y confirma (el id ya viene generado)."""
        self.db.add(row)
        await self.db.commit()

    async def get(self, device_id: str) -> Optional[DeviceCredential]:
        return await self.db.get(DeviceCredential, device_id)

    async def get_by_secret_hash(
        self, secret_hash: str
    ) -> Optional[DeviceCredential]:
        result = await self.db.execute(
            select(DeviceCredential).where(
                DeviceCredential.secret_hash == secret_hash
            )
        )
        return result.scalar_one_or_none()

    async def update_last_seen(self, device_id: str) -> None:
        """Best-effort: last_seen_at al acuñar un token."""
        await self.db.execute(
            update(DeviceCredential)
            .where(DeviceCredential.id == device_id)
            .values(last_seen_at=func.now())
        )
        await self.db.commit()

    async def save(self, row: DeviceCredential) -> None:
        """Persiste cambios sobre una fila existente (p.ej. revoked_at)."""
        self.db.add(row)
        await self.db.commit()
