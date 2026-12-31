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
from html import escape
import random
from typing import Dict

from app.core.config import settings
from app.services.email.approval_email_template import BRAND

WIDTH = 1200
HEIGHT = 630

# Ruta pública de la tarjeta bajo /api/v1 (S2).
CARD_PATH = "/api/v1/greetings/card"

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
