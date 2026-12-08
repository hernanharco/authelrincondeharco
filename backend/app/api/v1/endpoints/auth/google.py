# app/api/v1/endpoints/auth/google.py
import json
import logging
from html import escape
from typing import List
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from app.api.v1.dependencies import (
    get_auth_service,
    get_pending_request_notifier,
)
from app.api.v1.endpoints.auth.login_challenge import (
    get_login_challenge_service,
)
from app.core.config import settings
from app.core.geo import extract_request_location
from app.services.auth.AuthService import AuthService
from app.services.auth.LoginChallengeService import LoginChallengeService
from app.services.email.PendingRequestNotifier import PendingRequestNotifier

logger = logging.getLogger("authCore.google")

router = APIRouter()

REDIRECT_URI = f"{settings.backend_url}/api/v1/auth/callback"
FRONTEND_URL = settings.frontend_origin or "http://localhost:4321"


@router.get("/google")
async def google_login(redirect_to: str = "/dashboard"):
    """
    Inicia el flujo de Google OAuth.
    redirect_to se guarda en el state de OAuth para redirigir después del login.
    """
    state_payload = json.dumps({"redirect_to": redirect_to})

    auth_params = {
        "client_id": settings.google_client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "access_type": "offline",
        "prompt": "select_account",
        "state": state_payload,
    }
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(auth_params)}"
    return RedirectResponse(url=auth_url)


def _host_matches(host: str, allowed_domain: str) -> bool:
    """True si `host` es el propio dominio declarado o un subdominio estricto.

    `rincom.es.evil.com` NO matchea `rincom.es` (el sufijo no engaña).
    """
    clean_host = host.lower().rstrip(".")
    allowed = allowed_domain.lower().strip().rstrip(".")
    if allowed.startswith("*."):
        allowed = allowed[2:]
    if not allowed:
        return False
    return clean_host == allowed or clean_host.endswith(f".{allowed}")


def _allowed_redirect_hosts() -> List[str]:
    """Dominios que pueden recibir el hub token: los declarados en
    ALLOWED_REDIRECT_ORIGINS + el host del frontend propio del hub.
    """
    hosts = [str(h) for h in (settings.allowed_redirect_origins or [])]
    hub_host = (urlparse(FRONTEND_URL).hostname or "").lower()
    if hub_host:
        hosts.append(hub_host)
    return hosts


# Sólo el loopback califica para la relajación dev: un dominio real en la
# lista (copy-paste de ALLOWED_REDIRECT_ORIGINS, un sufijo público tipo
# "es") se IGNORA y no autoriza nada.
_DEV_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _allowed_redirect_dev_hosts() -> List[str]:
    """Entradas de ALLOWED_REDIRECT_DEV_ORIGINS que califican como dev.

    Lista fail-closed (vacía por defecto): sólo acepta hosts de loopback y
    con match exacto (sin la semántica de subdominios de la lista normal:
    `localhost` no cubre `evil.localhost`). Son los ÚNICOS hosts hacia los
    que el token puede salir por `http` o con puerto no estándar en
    producción; cualquier otra entrada se ignora y se registra en el log.
    """
    qualified: List[str] = []
    for entry in settings.allowed_redirect_dev_origins or []:
        host = str(entry).lower().strip().rstrip(".")
        if not host:
            continue
        if host in _DEV_LOOPBACK_HOSTS:
            qualified.append(host)
        else:
            logging.warning(
                "⛔ ALLOWED_REDIRECT_DEV_ORIGINS ignorada (no es loopback): %s",
                entry,
            )
    return qualified


def _is_allowed_redirect(url: str) -> bool:
    """S3 (apk-login-deeplink): el token solo sale hacia un host permitido.

    - https obligatorio en producción, salvo para hosts de loopback
      declarados en ALLOWED_REDIRECT_DEV_ORIGINS (login en local, p. ej.
      `http://localhost:5173/auth/callback`).
    - `https://bueno@evil.com` no engaña: se valida el hostname real.
    """
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        return False
    # Un puerto explícito solo se tolera fuera de producción (dev usa
    # localhost:5173 / :4321); en prod, rincom.es:8443 no es rincom.es.
    try:
        port = parsed.port
    except ValueError:
        return False
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False
    host = parsed.hostname
    if not host:
        return False

    # Host dev declarado → relajación ACOTADA de esquema y puerto (lo que no
    # se puede relajar en producción es justo esto), sólo para loopback y con
    # match exacto. El hostname real ya se validó arriba.
    dev_hosts = _allowed_redirect_dev_hosts()
    is_dev_host = host.lower().rstrip(".") in dev_hosts
    if not is_dev_host:
        if settings.is_production and port not in (None, 443, 80):
            return False
        if scheme == "http" and settings.is_production:
            return False

    if any(_host_matches(host, entry) for entry in _allowed_redirect_hosts()):
        return True
    # La lista dev entra SIEMPRE con match exacto: nunca por subdominios.
    return host.lower().rstrip(".") in dev_hosts


def _is_allowed_app_redirect(url: str) -> bool:
    """T6: URL de esquema propio (p. ej. `riderdefensa://auth/callback`) que
    está declarada en ALLOWED_REDIRECT_APP_URLS.

    El esquema de app es el único camino confiable para devolver el token
    cuando el login corre en el navegador de un APK: el navegador no maneja
    el esquema ⇒ el sistema operativo abre la app que lo declara. Se valida
    esquema + host + path (exacto o subcamino) contra la lista declarada.
    """
    allowed = [str(u) for u in (settings.allowed_redirect_app_urls or [])]
    if not allowed:
        return False
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if not scheme or scheme in ("http", "https"):
        return False
    # Mismo criterio que la rama web: ni userinfo (`riderdefensa://x@auth/…`)
    # ni puertos fuera del default.
    if parsed.username or parsed.password:
        return False
    try:
        if parsed.port is not None:
            return False
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    for entry in allowed:
        ref = urlparse(entry)
        if (ref.scheme or "").lower() != scheme:
            continue
        if (ref.hostname or "").lower() != host:
            continue
        ref_path = ref.path or ""
        if path == ref_path or path.startswith(f"{ref_path}/"):
            return True
    return False


def _get_frontend_redirect(state: str = "") -> str:
    """
    Extrae el redirect_to del state de OAuth.
    redirect_to puede ser URL completa (http://...) o ruta relativa (/dashboard).
    Si es completa, se usa directamente SOLO si su host está permitido
    (_is_allowed_redirect); si no, se cae al login del hub: el hub JWT nunca
    sale hacia un dominio no declarado. Si es relativa, se antepone FRONTEND_URL.
    """
    default = f"{FRONTEND_URL}/dashboard"
    if not state:
        return default
    try:
        payload = json.loads(state)
        redirect_to = payload.get("redirect_to", "")
        if not redirect_to:
            return default
        scheme = (urlparse(redirect_to).scheme or "").lower()
        if scheme and scheme not in ("http", "https"):
            if _is_allowed_app_redirect(redirect_to):
                return redirect_to
            logging.warning(
                "⛔ redirect_to rechazado (esquema de app no permitido): %s",
                redirect_to,
            )
            return f"{FRONTEND_URL}/login"
        # URL absoluta http(s): se valida contra la allowlist y se usa directa.
        # El esquema se compara en minúsculas (urlparse ya lo normaliza), así
        # que `HTTPS://…` no se cuela por la rama "relativa".
        if scheme in ("http", "https"):
            if _is_allowed_redirect(redirect_to):
                return redirect_to
            logging.warning(
                "⛔ redirect_to rechazado (host no permitido): %s", redirect_to
            )
            return f"{FRONTEND_URL}/login"
        # Si es ruta relativa, anteponer FRONTEND_URL
        return f"{FRONTEND_URL}{redirect_to}"
    except (json.JSONDecodeError, TypeError):
        return default


def _is_app_destination(url: str) -> bool:
    """True si `url` es el callback de un APK (esquema propio, no http/https).

    Sólo esas URLs necesitan la página intermedia: `_get_frontend_redirect` ya
    validó el esquema contra ALLOWED_REDIRECT_APP_URLS.
    """
    scheme = (urlparse(url).scheme or "").lower()
    return bool(scheme) and scheme not in ("http", "https")


def _challenge_from_redirect(url: str) -> str | None:
    """Valor del parámetro `challenge` en el redirect resuelto, si lo lleva.

    T2 (login-por-codigo): su presencia cambia el contrato del callback —
    se autoriza el challenge server-side y el token NO viaja en la URL (S1).
    """
    try:
        values = parse_qs(urlparse(url).query).get("challenge", [])
    except ValueError:
        return None
    return values[0] if values and values[0] else None


def _app_interstitial(url: str) -> HTMLResponse:
    """Página con un enlace visible hacia el esquema propio de la app.

    Un 307 a `riderdefensa://…` lo descarta el navegador en varios teléfonos
    (verificado en rider-defensa: la pestaña queda cargando, la app nunca
    recibe el token y el rider vuelve al login). La navegación a un esquema
    externo que nace de un gesto de la persona sí se honra, así que el token
    viaja en un `<a href>` que hay que tocar.

    El token va en la URL del enlace ⇒ `no-store` (que no quede en cachés) y
    `no-referrer` (que no salga en cabeceras) además del `<meta name=referrer>`.

    S4 (login-por-codigo): si el toque no abre la app, la página lo dice a
    los ~2 s. El bloque `#app-fallback` arranca `hidden` y el script inline
    lo revela sólo si la página sigue visible (si se ocultó antes, la app se
    abrió y no se muestra). Con APP_DOWNLOAD_URL declarada, el fallback añade
    el enlace secundario «Descargar la última versión». Script inline, sin
    recursos externos, y no-op cuando no hay `document`.
    """
    safe_url = escape(url, quote=True)
    download_href = ""
    if settings.app_download_url:
        safe_download = escape(str(settings.app_download_url), quote=True)
        download_href = (
            f'\n      <a class="download" href="{safe_download}" '
            'rel="noreferrer">Descargar la última versión</a>'
        )
    script = """<script>
  (function () {
    // S4: sin `document` (SSR / entorno sin navegador) esto es no-op.
    if (typeof document === "undefined") return;
    var cta = document.querySelector("a.cta");
    var fallback = document.getElementById("app-fallback");
    if (!cta || !fallback) return;
    var timer = null;
    function cancel() {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    }
    function reveal() {
      timer = null;
      if (document.visibilityState === "visible") fallback.hidden = false;
    }
    cta.addEventListener("click", function () {
      cancel();
      timer = setTimeout(reveal, 2000);
    });
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "hidden") cancel();
    });
    if (typeof window !== "undefined" && window.addEventListener) {
      window.addEventListener("pagehide", cancel);
    }
  })();
</script>"""
    return HTMLResponse(
        content=f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Abrir la aplicación</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center;
         padding: 24px; background: #0b0b0f; color: #f4f4f5;
         font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  .card {{ width: 100%; max-width: 360px; background: #18181b;
          border: 1px solid #27272a; border-radius: 16px;
          padding: 28px 24px; text-align: center; }}
  h1 {{ margin: 0 0 8px; font-size: 20px; }}
  p {{ margin: 0 0 20px; font-size: 14px; line-height: 1.5; color: #a1a1aa; }}
  .cta {{ display: block; padding: 14px 18px; border-radius: 10px;
         background: #4f46e5; color: #fff; font-size: 16px;
         font-weight: 600; text-decoration: none; }}
  .cta:active {{ background: #4338ca; }}
  .hint {{ margin: 18px 0 0; font-size: 12px; color: #71717a; }}
  .fallback {{ margin-top: 18px; padding-top: 16px; border-top: 1px solid #27272a;
              text-align: left; }}
  .fallback p {{ margin: 0 0 8px; font-size: 13px; line-height: 1.5; color: #e4e4e7; }}
  .fallback .fallback-title {{ font-weight: 600; color: #f4f4f5; }}
  .fallback .download {{ font-size: 13px; color: #818cf8; }}
</style>
</head>
<body>
  <main class="card">
    <h1>Abrir la aplicación</h1>
    <p>Tu sesión está lista. Tocá el botón para volver a la app y terminar de entrar.</p>
    <a class="cta" href="{safe_url}" rel="noreferrer">Abrir la aplicación</a>
    <p class="hint">Si el botón no abre nada, volvé a la app desde la pantalla de inicio del teléfono.</p>
    <div class="fallback" id="app-fallback" hidden>
      <p class="fallback-title">La aplicación no se abrió.</p>
      <p>Comprobá que tengas instalada la última versión de la aplicación. Si sigue sin abrir, volvé a la app desde la pantalla de inicio del teléfono e intentá otra vez desde allí.</p>{download_href}
    </div>
  </main>
  {script}
</body>
</html>""",
        status_code=200,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


def _status_or_error_redirect(state: str, query: str) -> Response:
    """
    Redirect de post-login no exitoso (pending / error) con `query` ya codificada
    ("status=pending" o "error=...").

    Si el flujo vino de un spoke — es decir, `_get_frontend_redirect(state)`
    resuelve a un redirect_to con origin distinto de FRONTEND_URL — se
    redirige a ese redirect_to conservando la query que el spoke entiende.
    Si no hay redirect_to (o es same-origin/relativo), se mantiene el destino
    histórico: FRONTEND_URL/login. Nunca se añade el token.
    """
    redirect_dest = _get_frontend_redirect(state)
    # El APK también necesita enterarse de un pendiente o de un error: un 307
    # al esquema propio se perdería igual que el del login exitoso.
    if _is_app_destination(redirect_dest):
        separator = "&" if "?" in redirect_dest else "?"
        return _app_interstitial(f"{redirect_dest}{separator}{query}")
    if redirect_dest.startswith(FRONTEND_URL):
        redirect_dest = f"{FRONTEND_URL}/login"
    separator = "&" if "?" in redirect_dest else "?"
    return RedirectResponse(url=f"{redirect_dest}{separator}{query}")


async def _notify_pending_best_effort(
    pending_notifier: PendingRequestNotifier,
) -> None:
    """Dispara el aviso a administradores sin poder romper el login (S6).

    El notificador ya es fail-open; este guard cubre cualquier error no
    previsto (incluido el de la propia sesión de BD).
    """
    try:
        await pending_notifier.notify_if_due()
    except Exception:  # noqa: BLE001 — S6: la solicitud nunca falla por el aviso
        logger.error("Falló el aviso de solicitudes pendientes", exc_info=True)


@router.get("/callback")
async def google_callback(
    code: str,
    request: Request,
    state: str = "",
    auth_service: AuthService = Depends(get_auth_service),
    pending_notifier: PendingRequestNotifier = Depends(get_pending_request_notifier),
    login_challenge_service: LoginChallengeService = Depends(
        get_login_challenge_service
    ),
):
    try:
        # Extraer el origin (sitio de origen) del redirect_to antes de procesar
        origin = None
        if state:
            try:
                payload = json.loads(state)
                redirect_to = payload.get("redirect_to", "")
                if redirect_to.startswith("http"):
                    parsed = urlparse(redirect_to)
                    # Extraer dominio principal: "www.rincom.es" -> "rincom"
                    host = parsed.hostname or ""
                    # Quitar "www." si existe
                    if host.startswith("www."):
                        host = host[4:]
                    # Extraer nombre del dominio antes del TLD: "rincom.es" -> "rincom"
                    origin = host.split(".")[0] if host else None
            except (json.JSONDecodeError, TypeError):
                pass

        try:
            user, internal_token, expires_in = await auth_service.process_google_login(
                code=code,
                redirect_uri=REDIRECT_URI,
                origin=origin,
                location=extract_request_location(request),
            )
        except HTTPException as exc:
            # S3: una solicitud nueva despierta el aviso a los administradores.
            # S6: fail-open — el resultado del login no depende del correo.
            if exc.detail == "PENDING_APPROVAL":
                await _notify_pending_best_effort(pending_notifier)
            raise

        # Login exitoso — setear cookie y redirigir
        is_prod = settings.is_production
        frontend_host = urlparse(FRONTEND_URL).hostname or "localhost"
        cookie_domain = f".{frontend_host.split('.', 1)[1]}" if is_prod else "localhost"

        # Determinar destino
        redirect_dest = _get_frontend_redirect(state)

        # ── T2 (login-por-codigo): el destino lleva `challenge=` ──────
        # El navegador SÓLO autoriza (S1): se marca el challenge con el
        # usuario y el token interno, y el Location sale SIN `token=`.
        # Sin `challenge`, el flujo de abajo es exactamente el de siempre.
        challenge = _challenge_from_redirect(redirect_dest)
        if challenge:
            await login_challenge_service.authorize(
                challenge, user.id, internal_token
            )

        is_superadmin = user.role.value == "SUPERADMIN" if hasattr(user, 'role') else False
        is_authcore_frontend = redirect_dest.startswith(FRONTEND_URL)

        if challenge:
            # Destino del spoke conservado tal cual (con `challenge=`):
            # ni el rewrite al dashboard/select-tenant del hub ni el token.
            pass
        elif is_superadmin and is_authcore_frontend:
            # SUPERADMIN en authCore → ir directo al dashboard
            redirect_dest = f"{FRONTEND_URL}/dashboard"
        elif is_authcore_frontend:
            # Usuario normal en authCore → select-tenant
            redirect_dest = f"{FRONTEND_URL}/select-tenant"
        # Si el destino es otro sitio (nanatamoda, rincom, etc.) → mantener el redirect_to original
        # El token se pasa vía cookie o PATH según el caso

        # Crear response con la URL correcta
        if challenge:
            # S1: sin `token=` en la URL — sólo `challenge=`. Sólo el
            # holder del verifier (la app) puede canjearlo por el token.
            response = (
                _app_interstitial(redirect_dest)
                if _is_app_destination(redirect_dest)
                else RedirectResponse(url=redirect_dest)
            )
        elif not redirect_dest.startswith(FRONTEND_URL):
            # Cross-origin: pasar token como query param para que el sitio lo reciba
            separator = "&" if "?" in redirect_dest else "?"
            token_url = f"{redirect_dest}{separator}token={internal_token}"
            # Esquema propio del APK → página con gesto de usuario; el 307 seco
            # lo descarta el navegador y la app se queda sin sesión.
            response = (
                _app_interstitial(token_url)
                if _is_app_destination(redirect_dest)
                else RedirectResponse(url=token_url)
            )
        else:
            response = RedirectResponse(url=redirect_dest)

        # Setear cookie en TODOS los casos
        response.set_cookie(
            key="access_token",
            value=internal_token,
            httponly=True,
            max_age=expires_in,
            path="/",
            samesite="none" if is_prod else "lax",
            secure=is_prod,
            domain=cookie_domain,
        )

        logging.info(f"✅ Login Google exitoso para: {user.email}")
        return response

    except HTTPException as e:
        if e.detail == "PENDING_APPROVAL":
            logging.info(f"⏳ Nuevo usuario registrado vía Google: pendiente de aprobación")
            return _status_or_error_redirect(state, "status=pending")

        logging.error(f"❌ Error en Google Callback: {e.detail}")
        return _status_or_error_redirect(
            state, f"error={urlencode({'detail': str(e.detail)})}"
        )
    except Exception as e:
        logging.error(f"❌ Error en Google Callback: {str(e)}")
        return _status_or_error_redirect(
            state, f"error={urlencode({'detail': 'Error técnico al procesar el login'})}"
        )
