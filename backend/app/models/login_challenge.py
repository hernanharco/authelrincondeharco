"""
LoginChallenge model — retos PKCE del login por código (feature
login-por-codigo, specs S1-S3).

Una fila = un challenge pedido por la app ANTES de abrir el navegador.
El verifier NUNCA llega al servidor: sólo el `code_challenge` (S256) que
la app calcula, y ni siquiera éste se guarda en claro — sólo su SHA-256
hex. El id del challenge tampoco se guarda en claro: `challenge_hash`
(SHA-256 hex) ES la clave primaria, con el índice que pide el lookup del
canje.

El callback de Google rellena `user_id` + `token` + `authorized_at` cuando
el `redirect_to` resuelto llevaba `challenge=` (el navegador sólo
autoriza); `used_at` marca el canje con el verifier (un solo uso).
`redirect_to` es el pedido en la creación (informativo: el callback
resuelve el destino desde el state de OAuth).
"""

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.models.base import Base


class LoginChallenge(Base):
    """Reto PKCE de un login (un solo uso, TTL configurable)."""

    __tablename__ = "login_challenges"

    challenge_hash = Column(
        String(64),
        primary_key=True,
        comment="SHA-256 hex del id del challenge — nunca en claro (PK = índice)",
    )

    code_challenge_hash = Column(
        String(64),
        nullable=False,
        comment="SHA-256 hex del code_challenge S256 — jamás el verifier",
    )

    redirect_to = Column(
        String(2048),
        nullable=False,
        comment="redirect_to pedido al crear el challenge",
    )

    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        comment="FK al usuario que autorizó — NULL = sin autorizar",
    )

    token = Column(
        String(4096),
        nullable=True,
        comment="JWT interno del hub — se entrega sólo al canje con el verifier",
    )

    expires_at = Column(
        DateTime(timezone=True),
        nullable=False,
        comment="Expiración del challenge (LOGIN_CHALLENGE_TTL_SECONDS)",
    )

    authorized_at = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="NULL = el navegador aún no autorizó (callback con challenge=)",
    )

    used_at = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="NULL = sin canjear; con valor = token ya entregado (un solo uso)",
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="Cuándo lo pidió la app",
    )

    def __repr__(self) -> str:
        return (
            f"<LoginChallenge(hash={self.challenge_hash[:12]}…, "
            f"user={self.user_id}, used={self.used_at is not None})>"
        )
