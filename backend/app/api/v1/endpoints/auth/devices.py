"""
Endpoints de credenciales de dispositivo (T3a, S10/S11/S12).

Tres rutas bajo /api/v1/auth:

- POST   /devices         → emite el secreto (UNA vez) con expiración 90 d
- POST   /devices/token   → canjea el secreto por un JWT `type:"device"`
- DELETE /devices/{id}    → revoca la credencial (idempotente)

El secreto viaja SIEMPRE en el body (nunca como Authorization: Bearer) y
en la BD solo vive como SHA-256. El JWT emitido no lleva `sid` ni rota el
secreto: con él el APK minte data tokens en /auth/data-token mientras su
cola drena sin navegador.
"""

from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.v1.dependencies import get_device_service
from app.api.v1.endpoints.auth.data_token import get_hub_token_claims
from app.core.security import get_current_active_user
from app.models.user import User
from app.schemas.auth import TokenResponse
from app.schemas.device import (
    DeviceCreateRequest,
    DeviceCreateResponse,
    DeviceTokenRequest,
)
from app.services.devices import DeviceService

router = APIRouter()

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Credencial de dispositivo inválida, revocada o expirada",
    headers={"WWW-Authenticate": "Bearer"},
)


# ── POST /auth/devices ──────────────────────────────────────────


@router.post("/devices", response_model=DeviceCreateResponse)
async def create_device(
    data: Optional[DeviceCreateRequest] = None,
    current_user: User = Depends(get_current_active_user),
    hub_claims: dict[str, Any] = Depends(get_hub_token_claims),
    service: DeviceService = Depends(get_device_service),
) -> DeviceCreateResponse:
    """Emite una credencial de dispositivo para el usuario autenticado.

    Requiere hub bearer (el rider está presente una sola vez, al instalar/
    vincular la app). El secreto se devuelve SOLO en esta respuesta.

    Returns:
        {id, label, secret, expires_at} — secret solo aquí, 90 días de vida

    Raises:
        HTTPException: 401 sin hub bearer o si el token no valida
    """
    # El tenant del claim del hub JWT queda en la fila (S10/A11): el mismo
    # que /users/select-tenant puso en este bearer.
    tenant_claim = hub_claims.get("tenant")
    tenant_id: Optional[str] = None
    if isinstance(tenant_claim, dict) and tenant_claim.get("id") is not None:
        tenant_id = str(tenant_claim["id"])

    row, secret, expires_at = await service.issue_credential(
        user_id=current_user.id,
        tenant_id=tenant_id,
        label=data.label if data else None,
    )
    return DeviceCreateResponse(
        id=row.id,
        label=row.label,
        secret=secret,
        expires_at=expires_at,
    )


# ── POST /auth/devices/token ────────────────────────────────────


@router.post("/devices/token", response_model=TokenResponse)
async def device_token(
    data: DeviceTokenRequest,
    service: DeviceService = Depends(get_device_service),
) -> TokenResponse:
    """Canjea el secreto de dispositivo por un JWT corto (`type:"device"`).

    El secreto va en el BODY, no como bearer. El token emitido hereda los
    claims del hub (sub, role, username, email, tenant) menos `sid`, y NO
    rota el secreto: dos tenedores no se revocan entre sí.

    Returns:
        {access_token, token_type, expires_in} (RS256, TTL del hub)

    Raises:
        HTTPException: 401 si el secreto es desconocido, la credencial
            está revocada/expirada o el usuario está inactivo
    """
    result = await service.mint_device_token(data.secret)
    if result is None:
        raise _UNAUTHORIZED
    token, expires_at = result
    expires_in = int((expires_at - datetime.now(timezone.utc)).total_seconds())
    return TokenResponse(access_token=token, token_type="bearer", expires_in=expires_in)


# ── DELETE /auth/devices/{id} ───────────────────────────────────


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_device(
    device_id: str,
    current_user: User = Depends(get_current_active_user),
    service: DeviceService = Depends(get_device_service),
) -> Response:
    """Revoca UNA credencial propia. Ajena o inexistente → 404.

    Idempotente: repetir el DELETE sobre una credencial ya revocada
    responde igual (204). No toca la sesión del navegador.
    """
    revoked = await service.revoke_credential(current_user.id, device_id)
    if not revoked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dispositivo no encontrado",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
