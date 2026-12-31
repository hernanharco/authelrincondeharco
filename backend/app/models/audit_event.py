"""
AuditEvent model — feature admin-audit-log (S1).

Una fila = una acción de administración ejecutada con éxito. Se inserta en
la MISMA sesión/transacción que la acción (S2): si la acción falla o se
deniega, no queda evento.

`actor_*` es un snapshot del admin autenticado en el momento de la acción
(NULL = llamada de sistema). `target_*` es un snapshot del usuario/tenant
afectado, para seguir identificando la acción tras futuras bajas. `details`
guarda los cambios from/to (+ snapshots) en JSON.
"""

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.sql import func

from app.models.base import Base


class AuditEvent(Base):
    """Evento de auditoría de una acción de administración."""

    __tablename__ = "admin_audit_events"

    id = Column(String(36), primary_key=True, comment="UUID del evento")

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="Cuándo se ejecutó la acción",
    )

    actor_user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="Admin que ejecutó la acción (NULL = sistema)",
    )
    actor_email = Column(
        String(255), nullable=True, comment="Snapshot del email del actor"
    )
    actor_role = Column(
        String(20), nullable=True, comment="Snapshot del rol del actor"
    )

    action = Column(
        Text, nullable=False, comment="Acción (membership.remove, user.status, …)"
    )

    target_user_id = Column(
        Integer, nullable=True, comment="Usuario afectado (sin FK: snapshot)"
    )
    target_user_email = Column(
        String(255), nullable=True, comment="Snapshot del email del objetivo"
    )
    target_tenant_id = Column(
        String(36), nullable=True, comment="Tenant afectado (sin FK: snapshot)"
    )
    target_tenant_slug = Column(
        String(50), nullable=True, comment="Snapshot del slug del tenant"
    )

    details = Column(
        JSON, nullable=True, comment="Cambios from/to + snapshots de target/tenant"
    )

    ip = Column(
        String(45),
        nullable=True,
        comment="IP del cliente (X-Forwarded-For si hay proxy)",
    )

    __table_args__ = (
        # Lectura del panel (S3 ordena por created_at desc)
        Index("ix_admin_audit_events_created_at", created_at.desc()),
        # Filtros del endpoint de lectura (S3): tenant y usuario objetivo
        Index("ix_admin_audit_events_target_tenant_id", "target_tenant_id"),
        Index("ix_admin_audit_events_target_user_id", "target_user_id"),
    )

    def __repr__(self) -> str:
        return f"<AuditEvent(action='{self.action}', actor={self.actor_email})>"
