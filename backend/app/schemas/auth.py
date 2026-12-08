"""
Schemas de Autenticación - Pydantic Models
"""

from typing import Optional
from pydantic import BaseModel, Field, EmailStr
from app.schemas.user import UserResponse


class LoginRequest(BaseModel):
    """Schema para login tradicional."""

    username: str = Field(..., description="Nombre de usuario o email")
    password: str = Field(..., min_length=1, description="Contraseña")


class GoogleLoginRequest(BaseModel):
    """Schema para login con Google."""

    token: str = Field(..., description="Token de Google OAuth")
    origin: Optional[str] = Field(
        default="google", description="Origen de la autenticación"
    )


class LoginResponse(BaseModel):
    """Schema para respuesta de login."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class TokenResponse(BaseModel):
    """Schema para respuesta de token."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int


class LoginChallengeRequest(BaseModel):
    """T2 (login-por-codigo): la app pide un challenge PKCE antes de abrir
    el navegador. El verifier NUNCA viaja; sólo el code_challenge S256."""

    code_challenge: str = Field(
        ...,
        min_length=1,
        max_length=256,
        description="BASE64URL(SHA-256(verifier)) sin padding (RFC 7636)",
    )
    code_challenge_method: str = Field(
        ..., description="Método PKCE; sólo se soporta S256"
    )
    redirect_to: str = Field(
        ...,
        min_length=1,
        max_length=2048,
        description=(
            "URL http(s) del spoke o ruta relativa del hub; validada "
            "contra las allowlists del callback"
        ),
    )


class LoginChallengeResponse(BaseModel):
    """Respuesta de POST /login-challenge."""

    challenge: str
    expires_in: int


class LoginExchangeRequest(BaseModel):
    """T2: la app canjea challenge + verifier al volver del navegador."""

    challenge: str = Field(..., min_length=1, max_length=256)
    code_verifier: str = Field(..., min_length=1, max_length=256)


class LoginExchangeResponse(BaseModel):
    """Mismo payload que el login de Google entrega a un spoke (contrato T2)."""

    access_token: str
    expires_in: int


class PasswordResetRequest(BaseModel):
    """Schema para solicitud de reset de contraseña."""

    email: EmailStr = Field(..., description="Email del usuario")


class PasswordResetConfirm(BaseModel):
    """Schema para confirmación de reset de contraseña."""

    token: str = Field(..., description="Token de reset")
    new_password: str = Field(..., min_length=6, description="Nueva contraseña")


class RefreshTokenRequest(BaseModel):
    """Schema para refresh token."""

    refresh_token: str = Field(..., description="Token de refresco")


class LogoutRequest(BaseModel):
    """Schema para logout."""

    token: Optional[str] = Field(default=None, description="Token a revocar")
