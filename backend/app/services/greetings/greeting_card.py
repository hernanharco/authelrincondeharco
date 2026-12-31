"""
Tarjeta SVG festiva generada en código (holiday-greetings, S2).

`GET /api/v1/greetings/card/{slug}.svg` sirve esta tarjeta 1200x630 a los
clientes de correo (sin auth). Todo el arte es procedural: gradiente de
fondo, confeti/destellos vectoriales determinísticos (la semilla es el
slug → la misma festividad siempre da la misma tarjeta) y el título
centrado «¡Feliz {name}!» con la marca RINCOM.ES.

Paletas propias para `navidad`, `ano-nuevo` y `cumpleanos`; una genérica
festiva para el resto del catálogo.
"""
from functools import lru_cache
from html import escape
from io import BytesIO
import random
from typing import Dict, Tuple

from PIL import Image, ImageDraw, ImageFont

from app.core.config import settings
from app.services.email.approval_email_template import BRAND, BRAND_URL

WIDTH = 1200
HEIGHT = 630

# Ruta pública de la tarjeta bajo /api/v1 (S2).
CARD_PATH = "/api/v1/greetings/card"

# Página HTML pública que comparte WhatsApp (S8: miniatura con meta OG).
SHARE_PATH = "/api/v1/greetings/share"

# Largo máximo del mensaje dentro de la tarjeta (evita desbordes).
MAX_MESSAGE_CHARS = 140

# Paletas propias por festividad (S2).
PALETTES: Dict[str, Dict[str, str]] = {
    "navidad": {
        "top": "#073B2A",
        "bottom": "#12805A",
        "accent": "#F5C518",
    },
    "ano-nuevo": {
        "top": "#0A1633",
        "bottom": "#1D4ED8",
        "accent": "#F5C518",
    },
    "cumpleanos": {
        "top": "#4A1D73",
        "bottom": "#BE185D",
        "accent": "#FBBF24",
    },
}

# Genérica festiva para el resto del catálogo (S2).
GENERIC_PALETTE: Dict[str, str] = {
    "top": "#7C2D12",
    "bottom": "#EA580C",
    "accent": "#FDE68A",
}


def palette_for(slug: str) -> Dict[str, str]:
    """Paleta de la festividad; genérica para slugs sin paleta propia."""
    return PALETTES.get(slug, GENERIC_PALETTE)


def card_url(slug: str) -> str:
    """URL absoluta de la tarjeta: `{backend_url}/api/v1/greetings/card/{slug}.svg`.

    `backend_url` sin barras finales para no duplicar el separador.
    """
    base = (settings.backend_url or "").rstrip("/")
    return f"{base}{CARD_PATH}/{slug}.svg"


def _confetti(rng: random.Random, accent: str) -> str:
    """Arte festivo procedural: círculos, confeti rotado y destellos."""
    parts = []
    for _ in range(46):
        x = rng.uniform(0, WIDTH)
        y = rng.uniform(0, HEIGHT)
        size = rng.uniform(4, 10)
        color = rng.choice([accent, "#FFFFFF"])
        opacity = rng.uniform(0.12, 0.45)
        kind = rng.random()
        if kind < 0.5:
            parts.append(
                f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{size:.0f}" '
                f'fill="{color}" fill-opacity="{opacity:.2f}"/>'
            )
        elif kind < 0.8:
            rotation = rng.uniform(0, 360)
            parts.append(
                f'<rect x="{x:.0f}" y="{y:.0f}" width="{size * 1.5:.0f}" '
                f'height="{size * 0.7:.0f}" rx="2" fill="{color}" '
                f'fill-opacity="{opacity:.2f}" '
                f'transform="rotate({rotation:.0f} {x:.0f} {y:.0f})"/>'
            )
        else:
            # Destello de 4 puntas.
            s = size * 3
            parts.append(
                f'<path d="M{x:.0f} {y - s:.0f} L{x + s * 0.25:.0f} '
                f"{y - s * 0.25:.0f} L{x + s:.0f} {y:.0f} "
                f"L{x + s * 0.25:.0f} {y + s * 0.25:.0f} L{x:.0f} "
                f"{y + s:.0f} L{x - s * 0.25:.0f} {y + s * 0.25:.0f} "
                f"L{x - s:.0f} {y:.0f} L{x - s * 0.25:.0f} "
                f"{y - s * 0.25:.0f} Z" f'" fill="{color}" '
                f'fill-opacity="{opacity:.2f}"/>'
            )
    return "\n    ".join(parts)


def greeting_card_svg(name: str, slug: str, message: str = "") -> str:
    """SVG 1200x630 con paleta propia del `slug`, título y marca.

    Args:
        name: nombre visible de la festividad (va en «¡Feliz {name}!»).
        slug: identificador de la festividad (elige la paleta y la semilla
            del arte procedural).
        message: mensaje de felicitación (opcional, centrado bajo el título).
    """
    palette = palette_for(slug)
    rng = random.Random(slug)
    title = escape(f"¡Feliz {name}!")
    label = escape(f"Felicitación de {name} de {BRAND}")

    message_line = ""
    if message:
        short = message if len(message) <= MAX_MESSAGE_CHARS else (
            message[: MAX_MESSAGE_CHARS - 1].rstrip() + "…"
        )
        message_line = (
            f'\n  <text x="600" y="372" text-anchor="middle" '
            f'font-family="Arial, Helvetica, sans-serif" font-size="26" '
            f'fill="#FFFFFF" fill-opacity="0.92">{escape(short)}</text>'
        )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-label="{label}">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{palette['top']}"/>
      <stop offset="100%" stop-color="{palette['bottom']}"/>
    </linearGradient>
  </defs>
  <rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg)"/>
  <circle cx="600" cy="315" r="430" fill="#FFFFFF" fill-opacity="0.07"/>
  <rect width="{WIDTH}" height="10" fill="{palette['accent']}"/>
  <rect y="{HEIGHT - 10}" width="{WIDTH}" height="10" fill="{palette['accent']}"/>
  <g>
    {_confetti(rng, palette['accent'])}
  </g>
  <rect x="120" y="188" width="960" height="234" rx="28" fill="#000000" fill-opacity="0.30"/>
  <text x="600" y="300" text-anchor="middle" font-family="Arial, Helvetica, sans-serif" font-size="84" font-weight="bold" fill="#FFFFFF">{title}</text>{message_line}
  <text x="600" y="560" text-anchor="middle" font-family="Arial, Helvetica, sans-serif" font-size="24" font-weight="bold" letter-spacing="6" fill="{palette['accent']}">{BRAND}</text>
</svg>"""


# ─── Tarjeta PNG y página share (S8: miniatura de WhatsApp) ─────


def card_png_url(slug: str) -> str:
    """URL absoluta del PNG de la tarjeta: `{backend_url}/api/v1/greetings/card/{slug}.png`."""
    base = (settings.backend_url or "").rstrip("/")
    return f"{base}{CARD_PATH}/{slug}.png"


def share_url(slug: str) -> str:
    """URL absoluta de la página share: `{backend_url}/api/v1/greetings/share/{slug}`."""
    base = (settings.backend_url or "").rstrip("/")
    return f"{base}{SHARE_PATH}/{slug}"


def _hex_to_rgb(value: str) -> Tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _mix(
    c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float
) -> Tuple[int, int, int]:
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """Fuente del sistema si está (DejaVu), si no la TrueType incluida en Pillow."""
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for base in ("/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/dejavu/"):
        try:
            return ImageFont.truetype(f"{base}{name}", size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow viejo sin tamaño escalable
        return ImageFont.load_default()


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    """Recorta con ellipsis si el texto no entra en `max_width` px."""
    if draw.textlength(text, font=font) <= max_width:
        return text
    cut = text
    while cut and draw.textlength(cut + "…", font=font) > max_width:
        cut = cut[:-1]
    return cut.rstrip() + "…"


@lru_cache(maxsize=32)
def greeting_card_png_bytes(name: str, slug: str, message: str = "") -> bytes:
    """PNG 1200x630 de la tarjeta (misma paleta y arte que el SVG de S2).

    WhatsApp no usa SVG para las miniaturas de enlaces: este PNG es la
    imagen del preview (`og:image`) de la página share (S8).
    """
    palette = palette_for(slug)
    top = _hex_to_rgb(palette["top"])
    bottom = _hex_to_rgb(palette["bottom"])
    accent = _hex_to_rgb(palette["accent"])

    img = Image.new("RGB", (WIDTH, HEIGHT), top)
    draw = ImageDraw.Draw(img)
    for y in range(HEIGHT):
        draw.line([(0, y), (WIDTH, y)], fill=_mix(top, bottom, y / (HEIGHT - 1)))

    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.ellipse([600 - 430, 315 - 430, 600 + 430, 315 + 430], fill=(255, 255, 255, 18))
    od.rectangle([0, 0, WIDTH, 10], fill=accent + (255,))
    od.rectangle([0, HEIGHT - 10, WIDTH, HEIGHT], fill=accent + (255,))

    rng = random.Random(slug)
    for _ in range(46):
        x = rng.uniform(0, WIDTH)
        y = rng.uniform(0, HEIGHT)
        size = rng.uniform(4, 10)
        color = accent if rng.random() < 0.5 else (255, 255, 255)
        opacity = rng.uniform(0.12, 0.45)
        kind = rng.random()
        alpha = int(opacity * 255)
        if kind < 0.5:
            od.ellipse([x - size, y - size, x + size, y + size], fill=color + (alpha,))
        elif kind < 0.8:
            od.rectangle(
                [x, y, x + size * 1.5, y + size * 0.7], fill=color + (alpha,)
            )
        else:
            s = size * 3
            od.polygon(
                [
                    (x, y - s),
                    (x + s * 0.25, y - s * 0.25),
                    (x + s, y),
                    (x + s * 0.25, y + s * 0.25),
                    (x, y + s),
                    (x - s * 0.25, y + s * 0.25),
                    (x - s, y),
                    (x - s * 0.25, y - s * 0.25),
                ],
                fill=color + (alpha,),
            )
    od.rounded_rectangle([120, 188, 1080, 422], radius=28, fill=(0, 0, 0, 77))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(img)

    title_font = _load_font(84, bold=True)
    title = _fit_text(draw, f"¡Feliz {name}!", title_font, WIDTH - 160)
    draw.text((600, 285), title, font=title_font, fill=(255, 255, 255), anchor="mm")

    if message:
        short = message if len(message) <= MAX_MESSAGE_CHARS else (
            message[: MAX_MESSAGE_CHARS - 1].rstrip() + "…"
        )
        msg_font = _load_font(26)
        msg = _fit_text(draw, short, msg_font, WIDTH - 280)
        draw.text((600, 372), msg, font=msg_font, fill=(240, 244, 248), anchor="mm")

    brand_font = _load_font(24, bold=True)
    draw.text((600, 560), BRAND, font=brand_font, fill=accent, anchor="mm")

    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def greeting_share_html(name: str, slug: str, message: str = "") -> str:
    """Página HTML pública con meta OG/Twitter para la miniatura de WhatsApp.

    WhatsApp toma `og:title`/`og:description`/`og:image` del HTML enlazado;
    el `og:image` es el PNG de la tarjeta (S8). La página muestra la tarjeta
    grande y el clic la abre a tamaño completo.
    """
    heading = escape(f"¡Feliz {name}!")
    title = escape(f"¡Feliz {name}! — {BRAND}")
    desc = escape(message or f"Felicitación de {name} de {BRAND}")
    png_url = escape(card_png_url(slug), quote=True)
    page_url = escape(share_url(slug), quote=True)
    brand_href = escape(BRAND_URL, quote=True)
    msg_block = f'<p class="msg">{escape(message)}</p>' if message else ""
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <meta name="description" content="{desc}">
  <meta property="og:type" content="website">
  <meta property="og:url" content="{page_url}">
  <meta property="og:title" content="{heading}">
  <meta property="og:description" content="{desc}">
  <meta property="og:image" content="{png_url}">
  <meta property="og:image:width" content="{WIDTH}">
  <meta property="og:image:height" content="{HEIGHT}">
  <meta property="og:image:type" content="image/png">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{heading}">
  <meta name="twitter:description" content="{desc}">
  <meta name="twitter:image" content="{png_url}">
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; min-height: 100vh; display: flex; flex-direction: column;
      align-items: center; justify-content: center; gap: 20px; padding: 24px;
      background: #0F172A; color: #F9FAFB; font-family: Arial, Helvetica, sans-serif; }}
    img {{ width: 100%; max-width: 960px; height: auto; border-radius: 16px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45); display: block; }}
    .card {{ position: relative; max-width: 960px; width: 100%; }}
    a.zoom {{ display: block; }}
    a.brand-hotspot {{ position: absolute; left: 50%; transform: translateX(-50%);
      bottom: 3%; width: 28%; height: 14%; display: block; border-radius: 8px;
      font-size: 0; color: transparent; }}
    a.brand-hotspot:hover {{ background: rgba(255, 255, 255, 0.10); }}
    h1 {{ margin: 0; font-size: 24px; text-align: center; }}
    .msg {{ margin: 0; max-width: 720px; text-align: center; color: #CBD5E1; font-size: 16px;
      line-height: 1.5; }}
    .brand {{ color: #94A3B8; font-size: 12px; letter-spacing: 2px; text-decoration: none; }}
  </style>
</head>
<body>
  <div class="card">
    <a class="zoom" href="{png_url}" target="_blank" rel="noopener noreferrer">
      <img src="{png_url}" alt="{heading} — tarjeta de felicitación" width="{WIDTH}" height="{HEIGHT}">
    </a>
    <a class="brand-hotspot" href="{brand_href}" target="_blank" rel="noopener noreferrer"
       aria-label="Ir a {BRAND}">{BRAND}</a>
  </div>
  <h1>{heading}</h1>
  {msg_block}
  <a class="brand" href="{brand_href}" target="_blank" rel="noopener noreferrer">{BRAND}</a>
</body>
</html>"""
