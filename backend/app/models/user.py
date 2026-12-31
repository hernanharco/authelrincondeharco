"""
User model.
Define la estructura de la tabla users en la base de datos.
Sin lógica de negocio — solo mapeo de columnas.
"""

from sqlalchemy import Column, String, Boolean, Date, Enum, Integer, DateTime, Text, ForeignKey
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from app.models.base import Base
from app.types.enums import UserRole, UserStatus


class User(Base):
    """
    Modelo ORM de la tabla users.
    Responsabilidad única: representar la estructura de datos en la BD.
    """

    __tablename__ = "users"

    # Llave primaria (Indispensable para SQLAlchemy)
    id = Column(
        Integer,
        primary_key=True,
        index=True,
        autoincrement=True,
        comment="ID único autoincremental",
    )

    username = Column(
        String(50),
        unique=True,
        index=True,
        nullable=False,
        comment="Nombre de usuario único para login",
    )

    email = Column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
        comment="Correo electrónico único del usuario",
    )

    password_hash = Column(
        String(255), nullable=False, comment="Contraseña hasheada (bcrypt)"
    )

    full_name = Column(
        String(100), nullable=False, comment="Nombre completo del usuario"
    )

    role = Column(
        Enum(UserRole),
        default=UserRole.USER,
        nullable=False,
        comment="Rol del usuario en el sistema",
    )

    status = Column(
        Enum(UserStatus),
        default=UserStatus.PENDING,
        nullable=False,
        comment="Estado de la cuenta del usuario",
    )

    is_active = Column(
        Boolean,
        default=False,
        nullable=False,
        comment="Bandera para control rápido de acceso",
    )

    # Cambio sugerido: DateTime es mejor para cálculos de tiempo que String
    last_login = Column(
        DateTime(timezone=True), nullable=True, comment="Fecha y hora del último login"
    )

    # Cambio sugerido: Integer para poder operar matemáticamente (+1)
    failed_login_attempts = Column(
        Integer,
        default=0,
        nullable=False,
        comment="Número de intentos fallidos de login",
    )

    is_locked = Column(
        Boolean,
        default=False,
        nullable=False,
        comment="Indica si la cuenta está bloqueada por seguridad",
    )

    origin = Column(
        String(255),
        nullable=True,
        comment="URL de origen desde donde el usuario solicitó acceso",
    )

    avatar_url = Column(
        String(500),
        nullable=True,
        comment="URL de la foto de perfil (Google OAuth)",
    )

    notes = Column(
        Text,
        nullable=True,
        comment="Notas del administrador sobre el usuario",
    )

    last_ip = Column(
        String(45),
        nullable=True,
        comment="Última dirección IP desde donde accedió",
    )

    # ── Ubicación de la solicitud de acceso (feature pending-request-insight) ──
    # Se captura una sola vez, al crear el usuario PENDING, desde las cabeceras
    # del CDN. Es un hecho histórico: no se recalcula en cada login.
    request_country = Column(
        String(2),
        nullable=True,
        comment="País (ISO-3166-1 alpha-2) desde donde se solicitó el acceso",
    )

    request_city = Column(
        String(128),
        nullable=True,
        comment="Ciudad desde donde se solicitó el acceso (cabecera del CDN)",
    )

    request_region = Column(
        String(128),
        nullable=True,
        comment="Región/provincia desde donde se solicitó el acceso (cabecera del CDN)",
    )

    approval_notified_at = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="Último aviso por correo a los administradores que incluyó esta solicitud",
    )

    # ── Cumpleaños automático por fecha (feature holiday-greetings, S4) ──
    birth_date = Column(
        Date,
        nullable=True,
        comment="Fecha de nacimiento (para el saludo automático de cumpleaños)",
    )

    birthday_notified_at = Column(
        DateTime(timezone=True),
        nullable=True,
        comment="Cuándo se envió la felicitación de cumpleaños de este año",
    )

    login_count = Column(
        Integer,
        default=0,
        nullable=False,
        comment="Total de inicios de sesión realizados",
    )

    # ── Tenant: a qué empresa pertenece este usuario ──────────────
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="FK al tenant (empresa) al que pertenece el usuario",
    )

    tenant = relationship("Tenant", backref="users")

    # Timestamps automáticos (Opcional pero muy recomendado)
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="Fecha de creación del registro",
    )

    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),  # ← añade esto
        onupdate=func.now(),
        comment="Última actualización del registro",
    )

    def __repr__(self) -> str:
        return f"<User(username='{self.username}', role='{self.role.value}')>"
