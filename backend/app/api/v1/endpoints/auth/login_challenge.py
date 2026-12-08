"""
Login por código (T2 — ODD login-por-codigo): PKCE sin token en el navegador.

- POST /login-challenge: la app pide un challenge (S256); el hub guarda
  sólo hashes + redirect_to + TTL —sin usuario— y responde
  `{challenge, expires_in}`.
- POST /login-exchange: la app canjea challenge + verifier por
  `{access_token, expires_in}` — el mismo token que el login de Google
  entrega a un spoke. Un solo uso; errores tipados 401.

La autorización NO ocurre acá: el callback de Google (google.py) ve el
`challenge=` en el redirect resuelto, marca el challenge (usuario + token)
y redirige sin `token=`.
"""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import (
    LIMIT_LOGIN_CHALLENGE,
    LIMIT_LOGIN_EXCHANGE,
    limiter,
)
from app.db.session import get_db
from app.schemas.auth import (
    LoginChallengeRequest,
    LoginChallengeResponse,
    LoginExchangeRequest,
    LoginExchangeResponse,
)
from app.services.auth.LoginChallengeService import LoginChallengeService

router = APIRouter()


def get_login_challenge_service(
    db: AsyncSession = Depends(get_db),
) -> LoginChallengeService:
    """Servicio de challenges con la sesión del request (mismo patrón que
    el resto de dependencias; vive acá porque dependencies.py queda fuera
    de las superficies de edición de T2)."""
    return LoginChallengeService(db)


@router.post("/login-challenge", response_model=LoginChallengeResponse)
@limiter.limit(LIMIT_LOGIN_CHALLENGE)
async def login_challenge(
    request: Request,
    response: Response,
    payload: LoginChallengeRequest,
    service: LoginChallengeService = Depends(get_login_challenge_service),
):
    """Pide un challenge PKCE (S256) antes de abrir el navegador.

    Valida el método y el redirect_to contra las allowlists del callback;
    un redirect rechazado responde 400 con error tipado y SIN ecoar la URL.

    Rate limit T6 (S1): 10/minute por IP (superficie sin autenticar que
    escribe en la BD); al excederlo responde la 429 del handler global de
    slowapi, sin ningún dato del challenge.
    """
    challenge, expires_in = await service.create(
        code_challenge=payload.code_challenge,
        code_challenge_method=payload.code_challenge_method,
        redirect_to=payload.redirect_to,
    )
    return LoginChallengeResponse(challenge=challenge, expires_in=expires_in)


@router.post("/login-exchange", response_model=LoginExchangeResponse)
@limiter.limit(LIMIT_LOGIN_EXCHANGE)
async def login_exchange(
    request: Request,
    response: Response,
    payload: LoginExchangeRequest,
    service: LoginChallengeService = Depends(get_login_challenge_service),
):
    """Canjea challenge + verifier por el token (un solo uso, S2/S3).

    Errores tipados 401: challenge_unknown, challenge_expired,
    challenge_not_authorized, challenge_used, verifier_mismatch.

    Rate limit T6 (S1): 20/minute por IP (superficie sin autenticar que
    puede consumir challenges); al excederlo responde la 429 del handler
    global de slowapi, sin ningún dato del challenge. El límite se evalúa
    ANTES del servicio: un 429 no consume ni muta el challenge.
    """
    access_token, expires_in = await service.exchange(
        challenge=payload.challenge, code_verifier=payload.code_verifier
    )
    return LoginExchangeResponse(access_token=access_token, expires_in=expires_in)
