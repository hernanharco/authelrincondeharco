"""
LoginChallengeService — retos PKCE del login por código (T2).

Contrato (ODD login-por-codigo):
- El navegador SÓLO autoriza: el callback de Google marca el challenge con
  el usuario y el token interno (`authorize`) y redirige sin `token=`.
- El token sólo sale a quien presenta el verifier (`exchange`); el
  verifier jamás viaja al servidor — sólo se guarda el hash SHA-256 del
  code_challenge, y las comparaciones son constant-time
  (hmac.compare_digest).
- Un challenge es de un solo uso (`used_at`, reclamado de forma atómica)
  y vence a los LOGIN_CHALLENGE_TTL_SECONDS.
- Errores tipados 401: challenge_unknown, challenge_expired,
  challenge_not_authorized, challenge_used, verifier_mismatch. Los tres
  que delatarían la EXISTENCIA de un challenge ajeno (unknown/expired/
  used) responden con el MISMO status y la misma forma `{"detail": code}`;
  el cuerpo no lleva ningún otro dato del challenge ni de su dueño.
"""

import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
from urllib.parse import urlparse

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.login_challenge import LoginChallenge

# ── Códigos de error tipados (contrato T2) ──────────────────────────────
ERR_UNKNOWN = "challenge_unknown"
ERR_EXPIRED = "challenge_expired"
ERR_NOT_AUTHORIZED = "challenge_not_authorized"
ERR_USED = "challenge_used"
ERR_VERIFIER_MISMATCH = "verifier_mismatch"
ERR_REDIRECT_NOT_ALLOWED = "redirect_not_allowed"
ERR_UNSUPPORTED_METHOD = "unsupported_code_challenge_method"


def _aware(value: datetime) -> datetime:
    """SQLite devuelve datetimes naive; Postgres, aware. Normaliza a UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def resolve_login_redirect(redirect_to: str) -> Optional[str]:
    """Resuelve `redirect_to` con la MISMA semántica que
    `_get_frontend_redirect` (allowlists del callback: ALLOWED_REDIRECT_
    ORIGINS, hosts dev y ALLOWED_REDIRECT_APP_URLS), pero RECHAZANDO en
    lugar de caer al destino por defecto: devuelve None cuando la forma no
    está permitida, para que el endpoint responda un error tipado sin
    ecoar jamás la URL.

    El import de google.py es local a propósito: google.py importa
    dependencies → services, un import arriba arriba cerraría el ciclo.
    """
    from app.api.v1.endpoints.auth.google import (
        FRONTEND_URL,
        _is_allowed_app_redirect,
        _is_allowed_redirect,
    )

    if not redirect_to or not redirect_to.strip():
        return None
    try:
        scheme = (urlparse(redirect_to).scheme or "").lower()
        if scheme and scheme not in ("http", "https"):
            # Esquema de app: sólo si está declarado (ALLOWED_REDIRECT_APP_URLS)
            return redirect_to if _is_allowed_app_redirect(redirect_to) else None
        if scheme in ("http", "https"):
            # URL absoluta: host real + allowlist (nunca por eco de la forma)
            return redirect_to if _is_allowed_redirect(redirect_to) else None
        # Ruta relativa → frontend propio del hub (misma semántica)
        if redirect_to.startswith("/"):
            return f"{FRONTEND_URL}{redirect_to}"
        # Forma desconocida (sin esquema y sin "/" inicial) → rechazo
        return None
    except Exception:  # noqa: BLE001 — formas rotas (puerto inválido, etc.)
        return None


class LoginChallengeService:
    """Ciclo de vida de un challenge: crear → autorizar → canjear."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(
        self,
        code_challenge: str,
        code_challenge_method: str,
        redirect_to: str,
    ) -> Tuple[str, int]:
        """Crea el challenge (S1): sólo hashes + redirect_to + TTL.

        Devuelve (challenge, expires_in). Rechaza con error tipado 400
        cualquier método distinto de S256 o un redirect_to fuera de las
        allowlists — sin ecoar la URL en la respuesta.
        """
        if code_challenge_method != "S256":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERR_UNSUPPORTED_METHOD,
            )
        if resolve_login_redirect(redirect_to) is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERR_REDIRECT_NOT_ALLOWED,
            )

        ttl = settings.login_challenge_ttl_seconds
        now = datetime.now(timezone.utc)
        # 32 bytes del CSPRNG del sistema (mismo generador que la librería
        # stdlib de tokens) → id de 43 chars base64url, 256 bits de entropía.
        challenge = base64.urlsafe_b64encode(os.urandom(32)).rstrip(b"=").decode(
            "ascii"
        )
        self.db.add(
            LoginChallenge(
                challenge_hash=_sha256_hex(challenge),
                code_challenge_hash=_sha256_hex(code_challenge),
                redirect_to=redirect_to,
                expires_at=now + timedelta(seconds=ttl),
            )
        )
        await self.db.commit()
        return challenge, ttl

    async def authorize(self, challenge: str, user_id: int, token: str) -> bool:
        """Marca el challenge como autorizado desde el callback de Google
        (usuario + token interno, guardados server-side).

        Best-effort: un challenge desconocido, vencido o ya canjeado no
        rompe el login del navegador (S5) — no hay fila que marcar y el
        canje posterior fallará con su error tipado.
        """
        now = datetime.now(timezone.utc)
        result = await self.db.execute(
            update(LoginChallenge)
            .where(
                LoginChallenge.challenge_hash == _sha256_hex(challenge),
                LoginChallenge.used_at.is_(None),
                LoginChallenge.expires_at > now,
            )
            .values(user_id=user_id, token=token, authorized_at=now)
        )
        await self.db.commit()
        return bool(result.rowcount)

    async def exchange(self, challenge: str, code_verifier: str) -> Tuple[str, int]:
        """Canjea challenge + verifier por el token (S2/S3).

        Validación, en orden: existe → no vencido → autorizado → verifier
        matchea (hmac.compare_digest) → sin usar. En éxito se marca
        `used_at` de forma atómica (un solo uso incluso ante carreras) y
        se devuelve (access_token, expires_in restante del JWT).
        """
        now = datetime.now(timezone.utc)
        challenge_hash = _sha256_hex(challenge)
        row = (
            await self.db.execute(
                select(LoginChallenge).where(
                    LoginChallenge.challenge_hash == challenge_hash
                )
            )
        ).scalar_one_or_none()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=ERR_UNKNOWN
            )
        if _aware(row.expires_at) <= now:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=ERR_EXPIRED
            )
        if row.authorized_at is None or row.user_id is None or not row.token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=ERR_NOT_AUTHORIZED,
            )

        # PKCE S256: verifier → BASE64URL(SHA-256(verifier)); se compara
        # el hash de ese valor contra el hash guardado, en tiempo constante.
        derived = base64.urlsafe_b64encode(
            hashlib.sha256(code_verifier.encode("utf-8")).digest()
        ).rstrip(b"=").decode("ascii")
        if not hmac.compare_digest(_sha256_hex(derived), row.code_challenge_hash):
            # S3 (T5): un verifier incorrecto es un intento de adivinanza y quema
            # el challenge. `not_authorized` NO se quema: la app puede despertar
            # antes de que el callback del hub marque la autorización y reintentar.
            burned = await self.db.execute(
                update(LoginChallenge)
                .where(
                    LoginChallenge.challenge_hash == challenge_hash,
                    LoginChallenge.used_at.is_(None),
                )
                .values(used_at=now)
            )
            if burned.rowcount == 1:
                await self.db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=ERR_VERIFIER_MISMATCH,
            )
        if row.used_at is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=ERR_USED
            )

        # Reclamo atómico del solo-uso: si otra petición ganó la carrera,
        # rowcount = 0 y el canje responde challenge_used.
        claim = await self.db.execute(
            update(LoginChallenge)
            .where(
                LoginChallenge.challenge_hash == challenge_hash,
                LoginChallenge.used_at.is_(None),
            )
            .values(used_at=now)
        )
        if claim.rowcount != 1:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=ERR_USED
            )
        await self.db.commit()

        # El JWT se mintió al autorizar: queda la vida restante.
        ttl = settings.access_token_expire_minutes * 60
        remaining = ttl - int((now - _aware(row.authorized_at)).total_seconds())
        return row.token, max(remaining, 0)
