"""
Schemas Pydantic del catálogo de felicitaciones (holiday-greetings, S1).

- `CelebrationCreate`: alta desde el panel. Valida mes 1-12 y día 1-31
  ANTES de llegar al endpoint: un body inválido responde 422 sin escribir
  nada en la base. El slug lo genera el servidor desde el nombre; el alta
  siempre crea una festividad ordinaria (`is_birthday=false`).
- `CelebrationOut`: forma de lectura (listado y alta), con `from_attributes`
  para mapear el modelo ORM.
"""
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class CelebrationCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    month: Optional[int] = Field(None, ge=1, le=12, description="Mes 1-12")
    day: Optional[int] = Field(None, ge=1, le=31, description="Día 1-31")
    message: str = Field(..., min_length=1)


class CelebrationOut(BaseModel):
    id: int
    name: str
    slug: str
    month: Optional[int] = None
    day: Optional[int] = None
    message: str
    is_birthday: bool
    is_active: bool
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class BroadcastResult(BaseModel):
    """Contadores de `POST /greetings/celebrations/{id}/send` (S3).

    `total` = usuarios activos; `sent` aceptados por Resend; `skipped`
    omitidos (sin email o fail-open sin API key); `failed` con excepción
    individual. Invariante: sent + skipped + failed == total.
    """

    total: int
    sent: int
    skipped: int
    failed: int
