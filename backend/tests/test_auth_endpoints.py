"""
Tests para endpoints de autenticación.
Cubren login tradicional, Google OAuth y gestión de tokens.
Async: usa httpx.AsyncClient + SQLAlchemy async.

Deriva vs la suite original (Fase 1):
- `test_google_callback_success` (issue #8) reescrito contra el flujo actual:
  el callback responde redirect 307 al frontend con cookie httpOnly
  `access_token` para usuarios existentes activos (sin postMessage); los
  usuarios NUEVOS quedan PENDING (sin auto-aprobación) y se redirigen a
  /login?status=pending SIN cookie (nuevo test con la misma fixture mock).
- El fixture viejo `mock_google_oauth` parcheaba `GoogleOAuthService.get_user_info`
  (firma muerta: ahora `get_user_info(token)`); ahora se parchea
  `exchange_code(code, redirect_uri)` — Authorization Code Flow, sin red.
- Comportamiento de /login (prod-hardening H2): responde JSON con
  `access_token` (sin cambios, backward compatible) Y setea la cookie
  httpOnly `access_token` con los mismos parámetros que el callback de Google
  (Max-Age = ACCESS_TOKEN_EXPIRE_MINUTES*60, SameSite/Secure por entorno).
- Nuevo test de rate limit: /login es 10/minute (slowapi); el override de
  conftest (`disable_rate_limiter`) debe impedir el 429 en la suite.

Cobertura extra (Fase 1, gate 80%): ramas del callback sin probar —
origin extraído del state (redirect_to absoluto), redirect cross-origin
con token por query param, SUPERADMIN → /dashboard, error de exchange,
email ausente, cuenta bloqueada, cuenta inactiva (comportamiento real,
bug reportado), excepción genérica y state con JSON inválido. Más tests
unitarios directos de `_get_frontend_redirect`.
"""
import json
import re
import pytest
from datetime import timedelta
from urllib.parse import unquote_plus
from fastapi import status
from sqlalchemy import select
# Importamos la herramienta de hashing real para evitar hardcoding de hashes
from app.main import app
from app.api.v1.dependencies import get_auth_service
from app.api.v1.endpoints.auth.google import FRONTEND_URL, _get_frontend_redirect
from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.schemas.auth import LoginRequest
from app.models.user import User, UserRole, UserStatus

pytestmark = pytest.mark.asyncio


class TestAuthEndpoints:
    """Tests para endpoints de autenticación"""

    async def test_login_success(self, client, db_session, test_user):
        """Test login exitoso con credenciales válidas"""
        db_session.add(test_user)
        await db_session.commit()

        login_data = LoginRequest(username="testuser", password="testpass")
        response = await client.post("/api/v1/auth/login", json=login_data.model_dump())

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["username"] == "testuser"

    async def test_login_invalid_credentials(self, client, db_session, test_user):
        """Test login con credenciales inválidas"""
        db_session.add(test_user)
        await db_session.commit()

        login_data = LoginRequest(username="testuser", password="wrongpass")
        response = await client.post("/api/v1/auth/login", json=login_data.model_dump())

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["detail"] == "Credenciales incorrectas"

    async def test_login_user_not_found(self, client):
        """Test login con usuario que no existe"""
        login_data = LoginRequest(username="nonexistent", password="anypass")
        response = await client.post("/api/v1/auth/login", json=login_data.model_dump())

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_login_success_sets_httponly_cookie(self, client, db_session, test_user):
        """Prod-hardening H2: login exitoso setea cookie `access_token` httpOnly
        con los MISMOS parámetros que el callback Google (Max-Age =
        ACCESS_TOKEN_EXPIRE_MINUTES*60 = 120 min, SameSite/Secure por entorno).
        El body JSON no cambia (backward compatibility).
        """
        db_session.add(test_user)
        await db_session.commit()

        login_data = LoginRequest(username="testuser", password="testpass")
        response = await client.post("/api/v1/auth/login", json=login_data.model_dump())

        assert response.status_code == status.HTTP_200_OK
        # El body JSON se mantiene intacto (backward compat)
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"

        # Cookie presente con atributos httpOnly y Max-Age = 120 min
        set_cookie = response.headers.get("set-cookie", "")
        assert "access_token=" in set_cookie
        assert "httponly" in set_cookie.lower()
        match = re.search(r"max-age=(\d+)", set_cookie, re.IGNORECASE)
        assert match is not None, f"sin Max-Age en: {set_cookie}"
        expected = settings.access_token_expire_minutes * 60  # 120*60 = 7200
        # tolerancia ≤5s: expires_in se trunca a entero segundos desde la emisión
        assert abs(int(match.group(1)) - expected) <= 5, (
            f"Max-Age {match.group(1)} != {expected}"
        )

    async def test_login_failure_sets_no_cookie(self, client, db_session, test_user):
        """Prod-hardening H2: login con credenciales inválidas NO setea cookie."""
        db_session.add(test_user)
        await db_session.commit()

        login_data = LoginRequest(username="testuser", password="wrongpass")
        response = await client.post("/api/v1/auth/login", json=login_data.model_dump())

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert "set-cookie" not in response.headers

    async def test_repeated_logins_do_not_rate_limit(self, client, db_session, test_user):
        """/login está limitado a 10/minute (slowapi).

        El fixture autouse `disable_rate_limiter` de conftest desactiva el
        limiter en tests: más de 10 logins seguidos NO deben responder 429.
        """
        db_session.add(test_user)
        await db_session.commit()

        login_data = LoginRequest(username="testuser", password="testpass")
        for _ in range(12):
            response = await client.post(
                "/api/v1/auth/login", json=login_data.model_dump()
            )
            assert response.status_code == status.HTTP_200_OK, response.text

    async def test_google_oauth_redirect(self, client):
        """Test que Google OAuth redirige correctamente"""
        response = await client.get("/api/v1/auth/google", follow_redirects=False)

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        assert "accounts.google.com" in response.headers["location"]

    async def test_google_callback_success(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Callback de Google con usuario existente y ACTIVO (issue #8, flujo nuevo).

        Flujo actual: 307 al frontend (usuario normal → /select-tenant) con
        cookie httpOnly `access_token` (Max-Age = expires_in del token JWT).
        """
        mock_google_exchange(
            {"email": "test@example.com", "name": "Test User"}
        )
        db_session.add(test_user)
        await db_session.commit()

        response = await client.get("/api/v1/auth/callback?code=test_code")

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        # Usuario NO superadmin en authCore frontend → select-tenant
        assert response.headers["location"].endswith("/select-tenant")

        set_cookie = response.headers.get("set-cookie", "")
        assert "access_token=" in set_cookie
        assert "httponly" in set_cookie.lower()
        match = re.search(r"max-age=(\d+)", set_cookie, re.IGNORECASE)
        assert match is not None
        # max_age = expires_in del token (ACCESS_TOKEN_EXPIRE_MINUTES, 120 min)
        assert 0 < int(match.group(1)) <= settings.access_token_expire_minutes * 60

    async def test_google_callback_new_user_pending(
        self, client, db_session, mock_google_exchange
    ):
        """Usuario nuevo vía Google → PENDING sin auto-aprobación.

        El usuario se crea con role=NONE, status=PENDING, is_active=False,
        NO se emite token ni cookie, y se redirige a /login?status=pending.
        """
        mock_google_exchange(
            {"email": "newuser@example.com", "name": "New User"}
        )

        response = await client.get("/api/v1/auth/callback?code=new_code")

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        assert response.headers["location"].endswith("/login?status=pending")
        # Sin cookie de sesión para usuarios pendientes
        assert "access_token" not in response.headers.get("set-cookie", "")

        # El usuario queda persistido como pendiente (no aprobado)
        result = await db_session.execute(
            select(User).where(User.email == "newuser@example.com")
        )
        user = result.scalar_one_or_none()
        assert user is not None
        assert user.status == UserStatus.PENDING
        assert user.role == UserRole.NONE
        assert user.is_active is False

    async def test_google_callback_superadmin_goes_to_dashboard(
        self, client, db_session, mock_google_exchange
    ):
        """SUPERADMIN en el frontend de authCore → redirect directo a /dashboard."""
        mock_google_exchange({"email": "root@example.com", "name": "Root"})
        db_session.add(
            User(
                username="root",
                email="root@example.com",
                full_name="Root",
                password_hash=get_password_hash("testpass"),
                role=UserRole.SUPERADMIN,
                status=UserStatus.ACTIVE,
                is_active=True,
                is_locked=False,
            )
        )
        await db_session.commit()

        response = await client.get("/api/v1/auth/callback?code=test_code")

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        assert response.headers["location"] == f"{FRONTEND_URL}/dashboard"
        assert "access_token=" in response.headers.get("set-cookie", "")

    async def test_google_callback_cross_origin_keeps_redirect_and_updates_origin(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """redirect_to absoluto de otro dominio → se conserva y el token viaja
        por query param; el origin extraído del host ("www.rincom.es" →
        "rincom") se persiste en el usuario.
        """
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        state = json.dumps({"redirect_to": "https://www.rincom.es/ofertas"})
        response = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = response.headers["location"]
        assert location.startswith("https://www.rincom.es/ofertas?token=")
        assert "access_token=" in response.headers.get("set-cookie", "")

        # AuthService actualiza user.origin con el dominio de origen
        result = await db_session.execute(
            select(User).where(User.email == "test@example.com")
        )
        user = result.scalar_one()
        await db_session.refresh(user)
        assert user.origin == "rincom"

    async def test_google_callback_without_challenge_still_hands_token_in_query(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Regresión T2 (S5): un redirect_to con query propia pero SIN
        `challenge` recibe el token EXACTAMENTE como antes —
        `?foo=bar&token=...`, cookie httpOnly incluida. La llegada de
        `challenge=` al callback no puede cambiar este flujo."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        state = json.dumps(
            {"redirect_to": "https://riderdefensa.rincom.es/auth/callback?foo=bar"}
        )
        response = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = response.headers["location"]
        assert location.startswith(
            "https://riderdefensa.rincom.es/auth/callback?foo=bar&token="
        )
        assert "challenge=" not in location
        set_cookie = response.headers.get("set-cookie", "")
        assert "access_token=" in set_cookie
        assert "httponly" in set_cookie.lower()

    async def test_google_callback_userinfo_without_email(
        self, client, mock_google_exchange
    ):
        """Google devuelve userinfo sin email → 400 → /login?error=..."""
        mock_google_exchange({"name": "Sin Email"})

        response = await client.get("/api/v1/auth/callback?code=test_code")

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = response.headers["location"]
        assert location.startswith(f"{FRONTEND_URL}/login?error=")
        assert "No se pudo obtener email de Google" in unquote_plus(location)

    async def test_google_callback_locked_user(
        self, client, db_session, mock_google_exchange
    ):
        """Usuario existente bloqueado → 403 del servicio → /login?error=."""
        mock_google_exchange({"email": "locked@example.com", "name": "Locked"})
        db_session.add(
            User(
                username="locked",
                email="locked@example.com",
                full_name="Locked",
                password_hash=get_password_hash("testpass"),
                role=UserRole.USER,
                status=UserStatus.ACTIVE,
                is_active=True,
                is_locked=True,
            )
        )
        await db_session.commit()

        response = await client.get("/api/v1/auth/callback?code=test_code")

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = response.headers["location"]
        assert location.startswith(f"{FRONTEND_URL}/login?error=")
        assert "Cuenta bloqueada" in unquote_plus(location)
        assert "access_token" not in response.headers.get("set-cookie", "")

    async def test_google_callback_inactive_user_still_gets_token(
        self, client, db_session, mock_google_exchange
    ):
        """Documenta el comportamiento REAL (bug de prod reportado, no fixeado):
        `process_google_login` solo valida status==PENDING e is_locked — un
        usuario desactivado (is_active=False, status=INACTIVE) recibe token
        igual que uno activo.
        """
        mock_google_exchange({"email": "inactive@example.com", "name": "Inactivo"})
        db_session.add(
            User(
                username="inactive",
                email="inactive@example.com",
                full_name="Inactivo",
                password_hash=get_password_hash("testpass"),
                role=UserRole.USER,
                status=UserStatus.INACTIVE,
                is_active=False,
                is_locked=False,
            )
        )
        await db_session.commit()

        response = await client.get("/api/v1/auth/callback?code=test_code")

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        assert response.headers["location"].endswith("/select-tenant")
        assert "access_token=" in response.headers.get("set-cookie", "")

    async def test_google_callback_exchange_failure(self, client, monkeypatch):
        """exchange_code revienta → AuthService lo envuelve en 400 → error redirect."""
        from app.services.auth.GoogleOAuthService import GoogleOAuthService

        async def _boom(self, code, redirect_uri):
            raise RuntimeError("sin red")

        monkeypatch.setattr(GoogleOAuthService, "exchange_code", _boom)

        response = await client.get("/api/v1/auth/callback?code=test_code")

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = response.headers["location"]
        assert location.startswith(f"{FRONTEND_URL}/login?error=")
        assert "Error en Google OAuth" in unquote_plus(location)

    async def test_google_callback_unexpected_error(self, client):
        """Excepción NO-HTTPException fuera del servicio → el handler genérico
        del callback responde /login?error=Error técnico..."""
        class _BoomAuthService:
            async def process_google_login(self, code, redirect_uri, origin=None):
                raise ValueError("boom")

        app.dependency_overrides[get_auth_service] = lambda: _BoomAuthService()
        try:
            response = await client.get("/api/v1/auth/callback?code=test_code")
        finally:
            app.dependency_overrides.pop(get_auth_service, None)

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = response.headers["location"]
        assert location.startswith(f"{FRONTEND_URL}/login?error=")
        assert "Error técnico al procesar el login" in unquote_plus(location)

    async def test_google_callback_invalid_state_json(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """state con JSON inválido → origin ignorado y destino por defecto
        (usuario normal en authCore → /select-tenant)."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        response = await client.get(
            "/api/v1/auth/callback",
            params={"code": "test_code", "state": "not-json"},
        )

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        assert response.headers["location"].endswith("/select-tenant")

    async def test_protected_endpoint_without_token(self, client):
        """Test acceso a endpoint protegido sin token"""
        response = await client.get("/api/v1/users/me")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_protected_endpoint_with_expired_token(self, client, db_session, test_user):
        """Test acceso con token expirado"""
        db_session.add(test_user)
        await db_session.commit()

        # Creamos un token con tiempo en el pasado
        expired_token = create_access_token(
            subject=str(test_user.id),
            expires_delta=timedelta(hours=-1)
        )
        headers = {"Authorization": f"Bearer {expired_token}"}
        response = await client.get("/api/v1/users/me", headers=headers)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED


class TestGetFrontendRedirect:
    """Tests unitarios de `_get_frontend_redirect` (destino post-login)."""

    async def test_empty_state_uses_default(self):
        assert _get_frontend_redirect("") == f"{FRONTEND_URL}/dashboard"

    async def test_missing_redirect_to_uses_default(self):
        assert _get_frontend_redirect(json.dumps({})) == (
            f"{FRONTEND_URL}/dashboard"
        )

    async def test_empty_redirect_to_uses_default(self):
        state = json.dumps({"redirect_to": ""})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/dashboard"

    async def test_relative_redirect_is_prefixed(self):
        state = json.dumps({"redirect_to": "/settings"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/settings"

    async def test_absolute_https_redirect_kept(self):
        """URL absoluta con host permitido (spoke declarado) → se conserva."""
        state = json.dumps(
            {"redirect_to": "https://riderdefensa.rincom.es/auth/callback"}
        )
        assert (
            _get_frontend_redirect(state)
            == "https://riderdefensa.rincom.es/auth/callback"
        )

    async def test_absolute_http_redirect_kept(self):
        """http sobrevive en dev y solo con host permitido (hub en localhost)."""
        state = json.dumps({"redirect_to": "http://localhost:5173/spoke"})
        assert _get_frontend_redirect(state) == "http://localhost:5173/spoke"

    async def test_invalid_json_uses_default(self):
        assert _get_frontend_redirect("not-json") == f"{FRONTEND_URL}/dashboard"


class TestAllowedRedirectPolicy:
    """S3 (apk-login-deeplink): el hub token solo puede salir a dominios
    declarados en ALLOWED_REDIRECT_ORIGINS. Un redirect_to desconocido cae
    al login del hub y NUNCA recibe el token en la query.
    """

    async def test_allowed_spoke_subdomain_is_kept(self):
        state = json.dumps(
            {"redirect_to": "https://riderdefensa.rincom.es/auth/callback"}
        )
        assert (
            _get_frontend_redirect(state)
            == "https://riderdefensa.rincom.es/auth/callback"
        )

    async def test_www_spoke_is_kept(self):
        state = json.dumps({"redirect_to": "https://www.rincom.es/ofertas"})
        assert _get_frontend_redirect(state) == "https://www.rincom.es/ofertas"

    async def test_hub_own_origin_is_kept(self):
        state = json.dumps({"redirect_to": f"{FRONTEND_URL}/dashboard"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/dashboard"

    async def test_unknown_host_is_rejected(self):
        state = json.dumps({"redirect_to": "https://evil.example.com/robar"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_suffix_spoof_is_rejected(self):
        """rincom.es.evil.example.com NO es un subdominio de rincom.es."""
        state = json.dumps({"redirect_to": "https://rincom.es.evil.example.com/"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_userinfo_trick_is_rejected(self):
        """https://dominio-bueno@evil.example.com → hostname real = evil."""
        state = json.dumps(
            {"redirect_to": "https://riderdefensa.rincom.es@evil.example.com/"}
        )
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_http_scheme_is_rejected_in_production(self, monkeypatch):
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        state = json.dumps(
            {"redirect_to": "http://riderdefensa.rincom.es/auth/callback"}
        )
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_env_allowlist_is_used(self, monkeypatch):
        monkeypatch.setattr(settings, "allowed_redirect_origins", ["otro.example.com"])
        kept = json.dumps({"redirect_to": "https://sub.otro.example.com/x"})
        assert _get_frontend_redirect(kept) == "https://sub.otro.example.com/x"
        rejected = json.dumps({"redirect_to": "https://riderdefensa.rincom.es/x"})
        assert _get_frontend_redirect(rejected) == f"{FRONTEND_URL}/login"

    async def test_explicit_port_is_rejected_in_production(self, monkeypatch):
        """En producción rincom.es:8443 no es rincom.es (m1 del verificador).
        En dev se tolera (los puertos de vite/astro no son un riesgo)."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        state = json.dumps({"redirect_to": "https://rincom.es:8443/x"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        dev = json.dumps({"redirect_to": "https://rincom.es:8443/x"})
        assert _get_frontend_redirect(dev) == "https://rincom.es:8443/x"

    async def test_uppercase_scheme_is_still_validated(self):
        """HTTPS:// no se cuela por la rama "ruta relativa" (m3)."""
        bad = json.dumps({"redirect_to": "HTTPS://evil.example.com/x"})
        assert _get_frontend_redirect(bad) == f"{FRONTEND_URL}/login"
        ok = json.dumps({"redirect_to": "HTTPS://www.rincom.es/ofertas"})
        assert _get_frontend_redirect(ok) == "HTTPS://www.rincom.es/ofertas"

    async def test_empty_allowlist_keeps_only_hub_host(self, monkeypatch):
        monkeypatch.setattr(settings, "allowed_redirect_origins", [])
        spoke = json.dumps({"redirect_to": "https://riderdefensa.rincom.es/x"})
        assert _get_frontend_redirect(spoke) == f"{FRONTEND_URL}/login"
        hub = json.dumps({"redirect_to": f"{FRONTEND_URL}/dashboard"})
        assert _get_frontend_redirect(hub) == f"{FRONTEND_URL}/dashboard"

    # --- Hosts de desarrollo declarados (ALLOWED_REDIRECT_DEV_ORIGINS) ---

    async def test_dev_origin_keeps_http_with_port_in_production(
        self, monkeypatch
    ):
        """Un host declarado como dev recibe el token por http y con puerto
        no estándar aunque el hub corra en producción (login en local)."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["localhost"])
        state = json.dumps({"redirect_to": "http://localhost:5173/auth/callback"})
        assert (
            _get_frontend_redirect(state) == "http://localhost:5173/auth/callback"
        )

    async def test_dev_origin_keeps_https_with_port_in_production(
        self, monkeypatch
    ):
        """La relajación cubre también https con puerto no estándar."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["localhost"])
        state = json.dumps({"redirect_to": "https://localhost:5173/x"})
        assert _get_frontend_redirect(state) == "https://localhost:5173/x"

    async def test_dev_origin_unset_still_rejects_localhost(self, monkeypatch):
        """Fail-closed: sin la variable declarada nada cambia."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", [])
        state = json.dumps({"redirect_to": "http://localhost:5173/auth/callback"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_dev_origin_does_not_open_other_hosts(self, monkeypatch):
        """Declarar localhost no autoriza a otros hosts a recibir http."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["localhost"])
        state = json.dumps({"redirect_to": "http://evil.example.com/robar"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_dev_origin_does_not_relax_regular_spokes(self, monkeypatch):
        """Un host en la lista normal NO gana http/puerto por el hecho de
        existir la lista dev: la relajación es sólo para hosts declarados
        como dev."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["localhost"])
        state = json.dumps({"redirect_to": "http://riderdefensa.rincom.es/x"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_dev_origin_still_rejects_userinfo(self, monkeypatch):
        """El chequeo de userinfo es previo a TODO: ni con un host dev
        declarado. `http://user@localhost:5173/` es el input aislante (el
        host SÍ califica, sólo lo frena userinfo); el de evil.com queda como
        red de seguridad del allowlist."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["localhost"])
        on_dev_host = json.dumps({"redirect_to": "http://user@localhost:5173/"})
        assert _get_frontend_redirect(on_dev_host) == f"{FRONTEND_URL}/login"
        other_host = json.dumps({"redirect_to": "http://localhost@evil.example.com/"})
        assert _get_frontend_redirect(other_host) == f"{FRONTEND_URL}/login"

    async def test_dev_origin_ignores_non_loopback_entries(self, monkeypatch):
        """F1: una entrada que no es loopback NO relaja nada ni autoriza
        entrega de token — declarar un dominio de producción en la lista dev
        por error de copy-paste no abre http ni puertos raros."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["rincom.es"])
        http = json.dumps({"redirect_to": "http://rincom.es/cb"})
        assert _get_frontend_redirect(http) == f"{FRONTEND_URL}/login"
        port = json.dumps({"redirect_to": "http://api.rincom.es:9999/cb"})
        assert _get_frontend_redirect(port) == f"{FRONTEND_URL}/login"

    async def test_dev_origin_ignores_bare_suffix_entries(self, monkeypatch):
        """F1: una entrada tipo sufijo público ("es") no habilita a todos
        los dominios `.es` a recibir el token por http."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["es"])
        state = json.dumps({"redirect_to": "http://evil.es/cb"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_dev_origin_matches_host_exactly(self, monkeypatch):
        """F3: `localhost` no cubre `evil.localhost` (match exacto, sin la
        semántica de subdominios de la lista normal)."""
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "allowed_redirect_dev_origins", ["localhost"])
        state = json.dumps({"redirect_to": "http://evil.localhost:5173/cb"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_google_callback_unknown_host_gets_no_token(
        self, client, db_session, test_user, mock_google_exchange
    ):
        """Integración: host no permitido en el callback → redirect al hub
        SIN `token=` en la URL (el JWT no sale del hub)."""
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        state = json.dumps({"redirect_to": "https://evil.example.com/robar"})
        response = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

        assert response.status_code == status.HTTP_307_TEMPORARY_REDIRECT
        location = response.headers["location"]
        assert location.startswith(FRONTEND_URL)
        assert "token=" not in location


class TestAllowedAppRedirect:
    """T6 (apk-login-deeplink): el esquema propio del APK
    (`riderdefensa://auth/callback`) solo recibe el token si está declarado
    en ALLOWED_REDIRECT_APP_URLS. Sin declaración = fail closed.
    """

    APP_URL = "riderdefensa://auth/callback"

    async def test_declared_app_url_is_kept(self, monkeypatch):
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        state = json.dumps({"redirect_to": self.APP_URL})
        assert _get_frontend_redirect(state) == self.APP_URL

    async def test_undeclared_app_url_is_rejected(self):
        """Default (lista vacía) → nunca se redirige a un esquema de app."""
        state = json.dumps({"redirect_to": self.APP_URL})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_other_app_path_is_rejected(self, monkeypatch):
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        for bad in (
            "riderdefensa://auth/otra",
            "riderdefensa://auth/callbackx",
            "riderdefensa://evil/callback",
            "otraapp://auth/callback",
        ):
            state = json.dumps({"redirect_to": bad})
            assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login", bad

    async def test_app_url_with_query_is_kept(self, monkeypatch):
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        url = f"{self.APP_URL}?status=pending"
        state = json.dumps({"redirect_to": url})
        assert _get_frontend_redirect(state) == url

    async def test_app_url_with_userinfo_is_rejected(self, monkeypatch):
        """`riderdefensa://x@auth/callback` — mismo truco que en la rama web."""
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        state = json.dumps({"redirect_to": "riderdefensa://x@auth/callback"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_app_url_with_port_is_rejected(self, monkeypatch):
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        state = json.dumps({"redirect_to": "riderdefensa://auth:8080/callback"})
        assert _get_frontend_redirect(state) == f"{FRONTEND_URL}/login"

    async def test_google_callback_app_url_renders_interstitial(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """Integración: con el esquema declarado, el token sale hacia la app
        por una PÁGINA con gesto de usuario, no por un 307.

        El 307 directo a `riderdefensa://…` lo descarta el navegador en varios
        teléfonos: la pestaña se queda cargando, la app nunca recibe el token y
        el rider vuelve al login. Un enlace que toca la persona sí se honra.
        """
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        state = json.dumps({"redirect_to": self.APP_URL})
        response = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

        assert response.status_code == status.HTTP_200_OK
        # Nada de Location: el navegador no debe seguir nada por su cuenta.
        assert "location" not in response.headers
        # El token viaja en el cuerpo: ni caché ni referrer pueden filtrarlo.
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert f'href="{self.APP_URL}?token=' in response.text
        assert "Abrir la aplicación" in response.text

    async def test_app_interstitial_keeps_the_nonce_and_escapes_the_query(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """El redirect_to del APK trae `?nonce=…`: el enlace lo conserva y el
        `&` sale escapado (el HTML se arma con el token dentro)."""
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()

        state = json.dumps({"redirect_to": f"{self.APP_URL}?nonce=abc123"})
        response = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

        assert response.status_code == status.HTTP_200_OK
        assert f'href="{self.APP_URL}?nonce=abc123&amp;token=' in response.text

    async def test_pending_for_app_url_renders_the_same_interstitial(
        self, client, db_session, mock_google_exchange, monkeypatch
    ):
        """Un usuario nuevo también vuelve a la app: `status=pending` no puede
        perderse en un 307 que el navegador no sigue."""
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        mock_google_exchange({"email": "nuevo@example.com", "name": "Nuevo"})

        state = json.dumps({"redirect_to": self.APP_URL})
        response = await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

        assert response.status_code == status.HTTP_200_OK
        assert "location" not in response.headers
        assert f'href="{self.APP_URL}?status=pending"' in response.text


class TestAppInterstitialFallback:
    """S4 (login-por-codigo): el interstitial nunca deja al usuario en
    silencio. Si el toque no abre la app, la página lo dice en el momento y
    ofrece la salida concreta (volver a la app / descargar la última versión).

    Todo se afirma contra el HTML servido (cuerpo + cabeceras), nunca contra
    los internos del generador.
    """

    APP_URL = "riderdefensa://auth/callback"
    DOWNLOAD_TEXT = "Descargar la última versión"

    async def _render(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """Login de Google devuelto a la app -> 200 con el interstitial."""
        monkeypatch.setattr(settings, "allowed_redirect_app_urls", [self.APP_URL])
        mock_google_exchange({"email": "test@example.com", "name": "Test User"})
        db_session.add(test_user)
        await db_session.commit()
        state = json.dumps({"redirect_to": self.APP_URL})
        return await client.get(
            "/api/v1/auth/callback", params={"code": "test_code", "state": state}
        )

    async def test_fallback_starts_hidden_and_script_wires_timer_visibility(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """El bloque de aviso ya está en el HTML pero OCULTO; el script inline
        arma un temporizador de ~2 s al tocar el CTA y lo revela sólo si la
        página sigue visible (si se ocultó, la app se abrió y no se muestra).
        """
        response = await self._render(
            client, db_session, test_user, mock_google_exchange, monkeypatch
        )

        # S5: nada de lo previo cambia — 200, sin Location, mismas cabeceras
        # y el token sigue en el enlace de la app.
        assert response.status_code == status.HTTP_200_OK
        assert "location" not in response.headers
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert f'href="{self.APP_URL}?token=' in response.text

        body = response.text
        # El bloque existe y arranca oculto (atributo `hidden` en su etiqueta).
        fallback_tag = re.search(r'<[^>]*id="app-fallback"[^>]*>', body)
        assert fallback_tag is not None, "falta el bloque #app-fallback"
        assert "hidden" in fallback_tag.group(0), "el bloque debe empezar oculto"
        # Copy en español: qué pasó y qué hacer (volver a la app / versión).
        assert "La aplicación no se abrió" in body
        assert "pantalla de inicio" in body
        # Cableado del temporizador/visibilidad en el script inline, y el
        # guard que lo convierte en no-op cuando no hay `document`.
        for marker in (
            "typeof document",
            "setTimeout",
            "clearTimeout",
            "2000",
            "visibilitychange",
            "pagehide",
            "visibilityState",
        ):
            assert marker in body, f"marca ausente en el HTML servido: {marker}"

    async def test_fallback_offers_the_download_url_when_configured(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """Con APP_DOWNLOAD_URL declarada, el fallback añade el enlace
        secundario «Descargar la última versión» con esa URL exacta."""
        download = "https://descargas.example.com/riderdefensa.apk"
        monkeypatch.setattr(settings, "app_download_url", download)

        response = await self._render(
            client, db_session, test_user, mock_google_exchange, monkeypatch
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.text
        assert self.DOWNLOAD_TEXT in body
        assert f'href="{download}"' in body

    async def test_fallback_without_download_url_renders_no_link(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """Sin APP_DOWNLOAD_URL el fallback sale igual, pero SIN el enlace
        secundario y sin ningún `href` vacío."""
        monkeypatch.setattr(settings, "app_download_url", None)

        response = await self._render(
            client, db_session, test_user, mock_google_exchange, monkeypatch
        )

        assert response.status_code == status.HTTP_200_OK
        body = response.text
        assert 'id="app-fallback"' in body
        assert self.DOWNLOAD_TEXT not in body
        assert 'href=""' not in body

    async def test_interstitial_keeps_the_page_self_contained(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """Guard (requisito 4): la página sigue autocontenida — un solo
        `<script>` inline y ningún recurso externo (sin `src`, sin `<link>`,
        sin `@import`)."""
        monkeypatch.setattr(settings, "app_download_url", None)

        response = await self._render(
            client, db_session, test_user, mock_google_exchange, monkeypatch
        )

        body = response.text
        assert body.count("<script") == 1
        assert "<script src" not in body
        assert "<link " not in body
        assert "@import" not in body

    async def test_download_url_is_escaped_like_the_token_url(
        self, client, db_session, test_user, mock_google_exchange, monkeypatch
    ):
        """El enlace de descarga pasa por el mismo escaping que el token:
        un `&` en la URL sale como `&amp;`, nunca crudo."""
        download = "https://descargas.example.com/apk?u=1&v=2"
        monkeypatch.setattr(settings, "app_download_url", download)

        response = await self._render(
            client, db_session, test_user, mock_google_exchange, monkeypatch
        )

        body = response.text
        assert 'href="https://descargas.example.com/apk?u=1&amp;v=2"' in body
        assert 'href="https://descargas.example.com/apk?u=1&v=2"' not in body


# --- FIXTURES ---

@pytest.fixture
def test_user():
    """
    Usuario de prueba. 
    Usamos get_password_hash para que GitGuardian no detecte un hash hardcodeado.
    """
    return User(
        username="testuser",
        email="test@example.com",
        full_name="Test User",
        # Generamos el hash de "testpass" dinámicamente
        password_hash=get_password_hash("testpass"),
        role=UserRole.USER,
        status=UserStatus.ACTIVE,
        is_active=True,
        is_locked=False
    )


@pytest.fixture
def mock_google_exchange(monkeypatch):
    """Instala un mock de GoogleOAuthService.exchange_code (sin red).

    Uso: `mock_google_exchange({"email": ..., "name": ...})`.
    Se parcha la CLASE con un método que recibe `self` (binding normal).
    """
    from app.services.auth.GoogleOAuthService import GoogleOAuthService

    def _install(userinfo: dict):
        async def _exchange(self, code, redirect_uri):
            return userinfo

        monkeypatch.setattr(GoogleOAuthService, "exchange_code", _exchange)

    return _install
