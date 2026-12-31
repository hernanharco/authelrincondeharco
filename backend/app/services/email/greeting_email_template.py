"""
Plantilla del correo de felicitación (holiday-greetings, S3).

Correo en español, HTML tabular con estilos inline coherente con
`approval_email_template.py` (misma marca, misma estructura de tablas
`role="presentation"`), saludo personalizado con el nombre del usuario,
el mensaje de la festividad y la tarjeta como `<img src="{card_url}">`.
Incluye versión texto plano con mensaje y URL.
"""
from html import escape

from app.services.email.approval_email_template import BRAND, BRAND_URL


def _brand_link(style: str) -> str:
    """Marca envuelta en un <a> explícito al sitio que sí responde 200.

    Mismo criterio que `approval_email_template._brand_link`: el texto
    suelto "RINCOM.ES" lo autolinkean los clientes de correo hacia
    https://rincom.es (apex, Cloudflare 526); con un <a> explícito el clic
    cae en www, que responde.
    """
    return f'<a href="{BRAND_URL}" style="{style}">{BRAND}</a>'


def greeting_subject(celebration_name: str) -> str:
    """Asunto en español que nombra la festividad."""
    return f"¡Feliz {celebration_name}!"


def greeting_html(full_name: str, message: str, card_url: str) -> str:
    """Cuerpo HTML: saludo personalizado, mensaje y tarjeta como <img>."""
    name = escape(full_name)
    body = escape(message)
    img_src = escape(card_url, quote=True)
    brand_href = escape(BRAND_URL, quote=True)
    return f"""<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;padding:0;background-color:#F1F5F9;font-family:Arial,Helvetica,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#F1F5F9;padding:32px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background-color:#FFFFFF;border-radius:12px;border:1px solid #E2E8F0;">
          <tr>
            <td style="background-color:#0F172A;padding:24px 32px;">
              <span style="font-size:20px;font-weight:bold;color:#FFFFFF;">{_brand_link("color:#FFFFFF;text-decoration:none;")}</span>
              <span style="font-size:12px;color:#94A3B8;display:block;margin-top:4px;">Felicitaciones</span>
            </td>
          </tr>
          <tr>
            <td style="padding:32px;">
              <h1 style="margin:0 0 16px;font-size:24px;line-height:32px;color:#0F172A;">&iexcl;Hola, {name}!</h1>
              <p style="margin:0 0 20px;font-size:16px;line-height:24px;color:#334155;">{body}</p>
              <table role="presentation" cellpadding="0" cellspacing="0" style="margin:0;">
                <tr>
                  <td>
                    <a href="{brand_href}" target="_blank" rel="noopener noreferrer" style="text-decoration:none;display:block;">
                      <img src="{img_src}" alt="Felicitación" width="536" style="display:block;width:100%;max-width:536px;height:auto;border-radius:12px;border:0;">
                    </a>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="background-color:#F8FAFC;padding:20px 32px;border-top:1px solid #E2E8F0;">
              <p style="margin:0;font-size:12px;line-height:18px;color:#94A3B8;">
                Este mensaje es automático; no respondas a este correo.<br>
                {_brand_link("color:#2563EB;text-decoration:underline;")} &mdash; Te deseamos lo mejor en esta fecha.
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def greeting_text(full_name: str, message: str, card_url: str) -> str:
    """Versión texto plano: saludo, mensaje y URL de la tarjeta."""
    return (
        f"¡Hola, {full_name}!\n\n"
        f"{message}\n\n"
        f"Ver tu tarjeta de felicitación: {card_url}\n\n"
        f"—\n{BRAND} — Te deseamos lo mejor en esta fecha.\n"
    )
