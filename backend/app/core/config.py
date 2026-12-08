import json
from typing import Any, List, Optional

from pydantic import Field, computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Configuración inteligente y agnóstica para authCore.
    Maneja la construcción de DB URL, Google OAuth y parseo robusto de CORS.
    """

    # --- Dominio de la aplicación ---
    APP_DOMAIN: str = Field("", alias="APP_DOMAIN")

    # --- Logging ---
    log_level: str = Field("INFO", alias="LOG_LEVEL")

    # Titulo del proyecto
    TITLE_BACKEND: str = Field("authCore-Backend", alias="TITLE_BACKEND")

    # --- Configuración de Pydantic ---
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,  # Permite que las variables funcionen en Mayus/Minus
        extra="ignore",  # Ignora variables sobrantes en el .env
    )

    # --- Identificación del Backend ---
    title_backend: str = Field("authCore-Backend", alias="TITLE_BACKEND")

    # --- Entorno y Debug ---
    ENVIRONMENT: str = "development"
    DEBUG: bool = Field(False, alias="DEBUG")
    SECRET_KEY: str = Field(..., alias="SECRET_KEY")

    # --- Base de Datos (Variables individuales) ---
    pg_host: str = Field(..., alias="PGHOST")
    pg_port: int = Field(5432, alias="PGPORT")
    pg_database: str = Field(..., alias="PGDATABASE")
    pg_user: str = Field(..., alias="PGUSER")
    pg_password: str = Field(..., alias="PGPASSWORD")
    pg_schema: str = Field("public", alias="PGSCHEMA")
    pg_sslmode: str = Field("disable", alias="PGSSLMODE")
    pg_channel_binding: str = Field("disable", alias="PGCHANNELBINDING")

    @computed_field
    @property
    def database_url(self) -> str:
        """
        Construye la URL de conexión asíncrona para SQLAlchemy + Psycopg3.
        Aplica aislamiento de Schema mediante search_path.
        """
        return (
            f"postgresql+psycopg://{self.pg_user}:{self.pg_password}@"
            f"{self.pg_host}:{self.pg_port}/{self.pg_database}?"
            f"options=-csearch_path%3D{self.pg_schema}&"
            f"sslmode={self.pg_sslmode}"
        )

    # --- Rate Limiting (slowapi) ---
    # "memory://" (default): almacenamiento en memoria, sin dependencias
    # externas — dev/test. En producción usar "redis://host:puerto".
    ratelimit_storage_uri: str = Field("memory://", alias="RATELIMIT_STORAGE_URI")

    # --- JWT Settings ---
    access_token_expire_minutes: int = Field(120, alias="ACCESS_TOKEN_EXPIRE_MINUTES")
    # Vida de una sesión persistente (refresh token del spoke): 90 días.
    # La rotación del refresh NO la extiende (se copia expires_at de la
    # familia). Feature: persistent-mobile-session (S4).
    refresh_session_expire_seconds: int = Field(
        7776000, alias="REFRESH_SESSION_EXPIRE_SECONDS"
    )
    algorithm: str = Field("RS256", alias="ALGORITHM")
    # Claim `iss` de los access/refresh tokens: la base URL del hub.
    # Los spokes (p. ej. Prixline) lo exigen al verificar (AUTH-FLOW.md);
    # el hub y los spokes comparten la clave RS256, así que sin `iss` un
    # token de cualquier otro spoke abriría cualquier admin. En producción
    # DEBE sobre escribirse con la URL pública (JWT_ISSUER en compose.prod):
    # https://api-authcore.rincom.es
    jwt_issuer: str = Field("http://localhost:8000", alias="JWT_ISSUER")
    # Claim `aud` opcional: si se configura (JWT_AUDIENCE), viaja en el token.
    jwt_audience: Optional[str] = Field(None, alias="JWT_AUDIENCE")
    API_V1_STR: str = "/api/v1"

    # --- Login por código (PKCE — feature login-por-codigo, S1-S3) ---
    # Vida máxima de un challenge de login: el navegador SÓLO autoriza
    # (callback de Google) y la app canjea con el verifier, que nunca sale
    # de la app. 10 minutos cubren volver del navegador al foco de la app.
    login_challenge_ttl_seconds: int = Field(
        600, alias="LOGIN_CHALLENGE_TTL_SECONDS"
    )

    # --- Claves RSA para RS256 ---
    # Si no se proveen, se auto-generan en app/core/crypto.py
    rsa_private_key: Optional[str] = Field(None, alias="RSA_PRIVATE_KEY")
    rsa_public_key: Optional[str] = Field(None, alias="RSA_PUBLIC_KEY")

    # --- Google OAuth ---
    google_client_id: str = Field("", alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field("", alias="GOOGLE_CLIENT_SECRET")

    # --- CORS Configuration (Lógica Robusta) ---
    # Usamos Any para evitar que Pydantic intente parsear el JSON antes de tiempo
    cors_origins: Any = Field(default_factory=list, alias="CORS_ORIGINS")

    @field_validator("cors_origins", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Any) -> List[str]:
        """
        Parsea dinámicamente: ["url1", "url2"], "url1, url2" o "*"
        """
        if not v:
            return []
        if isinstance(v, list):
            return [str(item).strip() for item in v]
        if isinstance(v, str):
            v = v.strip()
            # Si es formato JSON como tu .env: ["url", "url"]
            if v.startswith("[") and v.endswith("]"):
                try:
                    data = json.loads(v)
                    if isinstance(data, list):
                        return [str(i).strip() for i in data]
                except (json.JSONDecodeError, TypeError):
                    v = v.strip("[]")
            # Si es formato separado por comas o fallback
            return [i.strip().strip('"').strip("'") for i in v.split(",") if i.strip()]
        return []

    # --- Descarga de la app (interstitial S4, login-por-codigo) ---
    # URL pública del instalador / última versión. Si está declarada, el
    # fallback del interstitial de `auth/callback` muestra el enlace
    # «Descargar la última versión»; sin declaración no se emite ningún
    # enlace (ni href vacío). Opcional: None por defecto.
    app_download_url: Optional[str] = Field(None, alias="APP_DOWNLOAD_URL")

    # --- URLs de Frontend y Backend ---
    frontend_origin: Optional[str] = Field(None, alias="FRONTEND_ORIGIN")
    backend_url: str = Field("http://localhost:8000", alias="BACKEND_URL")

    # --- Redirects post-login permitidos (spokes) ---
    # Dominios registrables (sin esquema ni ruta) que pueden recibir el hub
    # token en la query (?token=) cuando el login de Google termina en un
    # sitio que no es el frontend propio del hub. Un subdominio estricto de
    # un dominio declarado también está permitido (riderdefensa.rincom.es
    # ⇒ rincom.es). El host del FRONTEND_URL siempre está permitido.
    # Si la variable no está declarada se usa rincom.es (deploy de rincom
    # funciona sin tocar nada); vacío explícito = solo el frontend del hub.
    allowed_redirect_origins: Any = Field(
        default_factory=lambda: ["rincom.es"], alias="ALLOWED_REDIRECT_ORIGINS"
    )

    # --- Hosts de desarrollo (login local contra el hub de producción) ---
    # Hosts que pueden recibir el hub token por `http://` y con puerto no
    # estándar (p. ej. `http://localhost:5173/auth/callback`), cosa que en
    # producción la lista normal nunca permite. Fail-closed: vacío por
    # defecto ⇒ sin la variable declarada nada cambia. Sólo se aceptan hosts
    # de LOOPBACK con match exacto (localhost, 127.0.0.1, ::1): cualquier
    # otra entrada —un dominio real por copy-paste, un sufijo público— se
    # ignora y se loguea, sin relajar nada. La relajación cubre sólo
    # esquema/puerto; el hostname real sigue validándose (userinfo).
    allowed_redirect_dev_origins: Any = Field(
        default_factory=list, alias="ALLOWED_REDIRECT_DEV_ORIGINS"
    )

    # --- Esquemas de app permitidos (APK que devuelve el login) ---
    # URLs completas de esquema propio, p. ej. riderdefensa://auth/callback.
    # Son las únicas que pueden recibir el hub token cuando el flujo corre en
    # una app nativa (el navegador no maneja ese esquema ⇒ el SO abre la app).
    # Vacío por defecto (fail closed): cada deployment declara sus apps.
    allowed_redirect_app_urls: Any = Field(
        default_factory=list, alias="ALLOWED_REDIRECT_APP_URLS"
    )

    @field_validator("allowed_redirect_app_urls", mode="before")
    @classmethod
    def assemble_allowed_redirect_app_urls(cls, v: Any) -> List[str]:
        """Parsea la lista de URLs de app: lista, JSON o coma-separada."""
        if not v:
            return []
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                try:
                    data = json.loads(v)
                    if isinstance(data, list):
                        return [str(i).strip() for i in data if str(i).strip()]
                except (json.JSONDecodeError, TypeError):
                    v = v.strip("[]")
            return [i.strip().strip('"').strip("'") for i in v.split(",") if i.strip()]
        return []

    @field_validator("allowed_redirect_origins", mode="before")
    @classmethod
    def assemble_allowed_redirect_origins(cls, v: Any) -> List[str]:
        """Parsea la lista de dominios permitidos: lista, JSON o coma-separada."""
        if not v:
            return []
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                try:
                    data = json.loads(v)
                    if isinstance(data, list):
                        return [str(i).strip() for i in data if str(i).strip()]
                except (json.JSONDecodeError, TypeError):
                    v = v.strip("[]")
            return [i.strip().strip('"').strip("'") for i in v.split(",") if i.strip()]
        return []

    @field_validator("allowed_redirect_dev_origins", mode="before")
    @classmethod
    def assemble_allowed_redirect_dev_origins(cls, v: Any) -> List[str]:
        """Parsea la lista de hosts de desarrollo: lista, JSON o coma-separada."""
        if not v:
            return []
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                try:
                    data = json.loads(v)
                    if isinstance(data, list):
                        return [str(i).strip() for i in data if str(i).strip()]
                except (json.JSONDecodeError, TypeError):
                    v = v.strip("[]")
            return [i.strip().strip('"').strip("'") for i in v.split(",") if i.strip()]
        return []

    # --- Correo transaccional (Resend) ---
    # Sin API key el envío se omite con warning (fail-open: la aprobación
    # de usuarios nunca depende del correo).
    resend_api_key: Optional[str] = Field(None, alias="RESEND_API_KEY")
    # Remitente. Resend exige un dominio verificado en la cuenta.
    emails_from: str = Field("RINCOM.ES <no-reply@rincom.es>", alias="EMAILS_FROM")

    # --- Cloudinary (Opcionales por si los usas luego) ---
    cloudinary_cloud_name: Optional[str] = Field(None, alias="CLOUDINARY_CLOUD_NAME")
    cloudinary_api_key: Optional[str] = Field(None, alias="CLOUDINARY_API_KEY")
    cloudinary_api_secret: Optional[str] = Field(None, alias="CLOUDINARY_API_SECRET")

    # --- Helpers ---
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() == "production"


# Instancia global única
settings = Settings()
