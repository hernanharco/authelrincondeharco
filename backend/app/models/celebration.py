"""
Celebration model — feature holiday-greetings (S1).

Una fila = un festejo del catálogo administrable (Navidad, Año Nuevo,
Cumpleaños y las que se agreguen). `month`/`day` son NULL para la
festividad de cumpleaños (`is_birthday=true`), que no tiene fecha fija:
el saludo se dispara contra la `birth_date` de cada usuario (S4).

Sin lógica de negocio — solo mapeo de columnas.
"""

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text
from sqlalchemy.sql import func

from app.models.base import Base


class Celebration(Base):
    """Festividad del catálogo de felicitaciones."""

    __tablename__ = "celebrations"

    id = Column(
        Integer,
        primary_key=True,
        index=True,
        autoincrement=True,
        comment="ID único autoincremental",
    )

    name = Column(String(100), nullable=False, comment="Nombre visible del festejo")

    slug = Column(
        String(100),
        unique=True,
        nullable=False,
        index=True,
        comment="Identificador URL único, generado desde el nombre",
    )

    month = Column(
        Integer,
        nullable=True,
        comment="Mes de la festividad 1-12 (NULL para cumpleaños)",
    )

    day = Column(
        Integer,
        nullable=True,
        comment="Día de la festividad 1-31 (NULL para cumpleaños)",
    )

    message = Column(
        Text, nullable=False, comment="Mensaje de felicitación en español"
    )

    is_birthday = Column(
        Boolean,
        default=False,
        nullable=False,
        comment="true = festividad de cumpleaños (automática por fecha)",
    )

    is_active = Column(
        Boolean,
        default=True,
        nullable=False,
        comment="false = no se sirve la tarjeta ni se envía",
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="Fecha de creación del registro",
    )

    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        comment="Última actualización del registro",
    )

    def __repr__(self) -> str:
        return f"<Celebration(slug='{self.slug}', month={self.month}, day={self.day})>"
