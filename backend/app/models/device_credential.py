"""
DeviceCredential model — credencial propia del APK (T3a, S10/S11/S12).

Una fila = una instalación de la app atada al `sub` del rider. El APK la
usa para acuñar sus propios JWT (`type:"device"`) y con ellos mintir data
tokens mientras su cola de subida drena sin navegador.

Qué ES:
- Un secreto opaco emitido UNA vez (devuelto solo en la respuesta de
  creación); en la BD vive únicamente como SHA-256 hex (`secret_hash`),
  igual que el refresh de las sesiones.
- Revocable por dispositivo (DELETE) sin desloguear al rider en ningún
  otro lado; `expires_at` = 90 días desde la creación.

Qué NO es (a propósito):
- NO es el refresh token del usuario: el refresh viaja en el body de
  /auth/refresh, rota en cada uso y su reuso revoca la familia entera de
  la sesión (reuse detection en auth/sessions.py). Aquí NO hay rotación
  al usar: dos tenedores del mismo secreto no se pueden revocar mutuamente
  ni tumbar la sesión del navegador.
- NO agrupa familias ni dispara reuse detection: la revocación toca solo
  esta fila.

`tenant_id` replica el claim `tenant` del hub JWT con el que se emitió
(la membresía real vive en user_tenants); no es FK porque el claim puede
sobrevivir a la fila del tenant y al revés.
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.models.base import Base


class DeviceCredential(Base):
    """Credencial de dispositivo emitable/revocable por su dueño."""

    __tablename__ = "device_credentials"

    id = Column(
        String(36),
        primary_key=True,
        comment="UUID de la credencial",
    )

    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="FK al usuario (rider) dueño de la credencial",
    )

    tenant_id = Column(
        String(36),
        nullable=True,
        index=True,
        comment="Claim tenant del hub JWT usado al emitirla (NULL = sin tenant)",
    )

    label = Column(
        String(100),
        nullable=True,
        comment="Etiqueta libre, p.ej. 'Android'",
    )

    secret_hash = Column(
        String(64),
        nullable=False,
        unique=True,
        index=True,
        comment="SHA-256 hex del secreto — nunca en claro",
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="Emisión — de aquí corren los 90 días",
    )

    last_seen_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="Última vez que el secreto acuñó un token (best-effort)",
    )

    expires_at = Column(
        DateTime(timezone=True),
        nullable=False,
        comment="Expiración (90 d desde la creación; no se extiende)",
    )

    revoked_at = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="NULL = vigente; con valor = revocada por su dueño",
    )

    def __repr__(self) -> str:
        return (
            f"<DeviceCredential(id={self.id}, user={self.user_id}, "
            f"revoked={self.revoked_at is not None})>"
        )
