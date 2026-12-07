"""
Schemas de credenciales de dispositivo (T3a, S10/S11/S12).

Contrato: el secreto se devuelve UNA sola vez (POST /auth/devices) y
después solo viaja como SHA-256 en BD; para acuñar tokens se manda en el
BODY de POST /auth/devices/token, nunca como Authorization: Bearer.
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class DeviceCreateRequest(BaseModel):
    """POST /auth/devices → body opcional con una etiqueta libre."""

    label: Optional[str] = Field(
        None, max_length=100, description="Etiqueta libre, p.ej. 'Android'"
    )


class DeviceCreateResponse(BaseModel):
    """POST /auth/devices → el secreto solo existe en esta respuesta."""

    id: str = Field(..., description="UUID de la credencial de dispositivo")
    label: Optional[str] = Field(None, description="Etiqueta al emitirla")
    secret: str = Field(
        ..., description="Secreto opaco (en BD solo su SHA-256 hex)"
    )
    expires_at: datetime = Field(
        ..., description="Expiración (90 días desde la creación)"
    )


class DeviceTokenRequest(BaseModel):
    """POST /auth/devices/token → el secreto va en el body, no como bearer."""

    secret: str = Field(
        ..., description="Secreto entregado al crear la credencial"
    )
