#!/usr/bin/env python3
"""
Builds PaceMaker (Cadence Carl / Cadence Clara) canonical 512x512 serrated tax-stamp
verification seals (PNG + SVG with exact visual parity) and transparent die-cut sticker
portraits directly from the canonical Option C portraits (`assets/carl-dark.png`,
`assets/clara-dark.png`).

PaceMaker is a LIGHT-IDENTITY, DUAL-VARIANT persona:
  - Light default (`alabaster-editorial`):
      assets/seal.{png,svg}, assets/seal-light.{png,svg}
      assets/seal-carl.{png,svg}, assets/seal-carl-light.{png,svg}
      assets/seal-clara.{png,svg}, assets/seal-clara-light.{png,svg}
  - Dark variant (`obsidian-brass`):
      assets/seal-dark.{png,svg}
      assets/seal-carl-dark.{png,svg}
      assets/seal-clara-dark.{png,svg}
  - Canonical transparent die-cut stickers:
      assets/carl-sticker.png, assets/clara-sticker.png

Usage:
  python3 scripts/build-assets.py
  # or:
  uv run --with pillow python3 scripts/build-assets.py
"""

from __future__ import annotations

import base64
import io
import math
import os
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

# Zero-purple PaceMaker brand palettes (Alabaster Editorial Light & Obsidian Brass Dark)
PALETTES: dict[tuple[str, str], dict[str, tuple[int, int, int, int]]] = {
    ("carl", "light"): {
        "ground": (246, 243, 236, 255),      # #F6F3EC Alabaster Editorial
        "surface": (237, 230, 216, 255),     # #EDE6D8 Warm Parchment
        "ink": (22, 21, 19, 255),            # #161513 Deep Obsidian Ink
        "accent": (125, 75, 16, 255),        # #7D4B10 Burnished Brass
        "accent2": (31, 83, 76, 255),        # #1F534C Deep Telemetry Teal
        "ribbon_fill": (125, 75, 16, 255),   # #7D4B10 Burnished Brass (6.95:1 vs #FFF)
        "rim_outline": (22, 21, 19, 64),
    },
    ("carl", "dark"): {
        "ground": (13, 17, 23, 255),         # #0D1117 Obsidian Midnight
        "surface": (22, 28, 36, 255),        # #161C24 Deep Slate Steel
        "ink": (244, 240, 230, 255),         # #F4F0E6 Warm Alabaster Cream
        "accent": (217, 155, 78, 255),       # #D99B4E Warm Brass Gold
        "accent2": (94, 178, 171, 255),      # #5EB2AB Signal Telemetry Teal
        "ribbon_fill": (138, 82, 18, 255),   # #8A5212 Deep Burnished Brass (6.02:1 vs #FFF)
        "rim_outline": (244, 240, 230, 56),
    },
    ("clara", "light"): {
        "ground": (246, 243, 236, 255),      # #F6F3EC Alabaster Editorial
        "surface": (237, 230, 216, 255),     # #EDE6D8 Warm Parchment
        "ink": (22, 21, 19, 255),            # #161513 Deep Obsidian Ink
        "accent": (31, 83, 76, 255),         # #1F534C Deep Telemetry Teal
        "accent2": (125, 75, 16, 255),       # #7D4B10 Burnished Brass
        "ribbon_fill": (31, 83, 76, 255),    # #1F534C Deep Telemetry Teal (8.63:1 vs #FFF)
        "rim_outline": (22, 21, 19, 64),
    },
    ("clara", "dark"): {
        "ground": (13, 17, 23, 255),         # #0D1117 Obsidian Midnight
        "surface": (22, 28, 36, 255),        # #161C24 Deep Slate Steel
        "ink": (244, 240, 230, 255),         # #F4F0E6 Warm Alabaster Cream
        "accent": (94, 178, 171, 255),       # #5EB2AB Signal Telemetry Teal
        "accent2": (217, 155, 78, 255),      # #D99B4E Warm Brass Gold
        "ribbon_fill": (27, 107, 99, 255),   # #1B6B63 Deep Signal Teal (6.15:1 vs #FFF)
        "rim_outline": (244, 240, 230, 56),
    },
}

VARIANT_META = {
    "carl": {
        "codename": "CADENCE CARL",
        "title_name": "Cadence Carl",
        "source": "carl-dark.png",
        "sticker": "carl-sticker.png",
    },
    "clara": {
        "codename": "CADENCE CLARA",
        "title_name": "Cadence Clara",
        "source": "clara-dark.png",
        "sticker": "clara-sticker.png",
    },
}


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    def chan(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def contrast_ratio(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    l1 = _relative_luminance(c1)
    l2 = _relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def load_mono_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    linux_paths = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
            "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf",
            "/usr/share/fonts/liberation-mono/LiberationMono-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
            "/usr/share/fonts/liberation-mono/LiberationMono-Regular.ttf",
        ]
    )
    windows_paths = (
        ["C:/Windows/Fonts/consolab.ttf", "C:/Windows/Fonts/consola.ttf"]
        if bold
        else ["C:/Windows/Fonts/consola.ttf"]
    )
    candidates = [
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Monaco.ttf",
        "/Library/Fonts/Courier New Bold.ttf" if bold else "/Library/Fonts/Courier New.ttf",
        (
            "/System/Library/Fonts/Supplemental/Courier New Bold.ttf"
            if bold
            else "/System/Library/Fonts/Supplemental/Courier New.ttf"
        ),
        *linux_paths,
        *windows_paths,
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            try:
                idx = 1 if (bold and candidate.endswith(".ttc")) else 0
                return ImageFont.truetype(candidate, size=size, index=idx)
            except Exception:
                try:
                    return ImageFont.truetype(candidate, size=size)
                except Exception:
                    continue
    return ImageFont.load_default()


def extract_sticker_from_dark_portrait(src_path: Path) -> Image.Image:
    """
    Extracts a clean transparent-background monochrome comic-ink die-cut sticker
    from a dark-framed portrait (`*-dark.png`).

    Because the portrait already carries a closed crisp white vinyl die-cut border
    around the character and ink-splatter clusters, exterior flood-fill from the
    4 corners cleanly isolates the dark backdrop without touching any interior ink.
    Edge transition pixels along the outer white border are un-premultiplied to
    pure white with smooth alpha so zero dark fringe appears on light parchment.
    """
    im = Image.open(src_path).convert("RGBA")
    w, h = im.size
    px = im.load()

    corners = [px[0, 0][:3], px[w - 1, 0][:3], px[0, h - 1][:3], px[w - 1, h - 1][:3]]
    bg_r = sum(c[0] for c in corners) / 4.0
    bg_g = sum(c[1] for c in corners) / 4.0
    bg_b = sum(c[2] for c in corners) / 4.0
    bg_luma = 0.2126 * bg_r + 0.7152 * bg_g + 0.0722 * bg_b

    # 1. Flood-fill strictly exterior background pixels (connected to corners)
    exterior = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()

    def is_bg_pixel(r: int, g: int, b: int) -> bool:
        return abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b) <= 45

    for cx, cy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        r, g, b, _ = px[cx, cy]
        if is_bg_pixel(r, g, b):
            idx = cy * w + cx
            if not exterior[idx]:
                exterior[idx] = 1
                q.append((cx, cy))

    while q:
        x, y = q.popleft()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                nidx = ny * w + nx
                if not exterior[nidx]:
                    r, g, b, _ = px[nx, ny]
                    if is_bg_pixel(r, g, b):
                        exterior[nidx] = 1
                        q.append((nx, ny))

    # 2. Un-premultiply 3-pixel anti-aliased fringe along outer edge of white die-cut border
    #    so blending over light parchment has zero dark halo while dark mode stays silky smooth.
    out = im.copy()
    opx = out.load()

    frontier: list[tuple[int, int]] = []
    seen_edge = bytearray(w * h)

    for y in range(h):
        row = y * w
        for x in range(w):
            if exterior[row + x]:
                opx[x, y] = (0, 0, 0, 0)
            else:
                # Check if touching exterior
                touching = False
                for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    if 0 <= nx < w and 0 <= ny < h and exterior[ny * w + nx]:
                        touching = True
                        break
                if touching:
                    frontier.append((x, y))
                    seen_edge[row + x] = 1

    for _ring in range(3):
        next_frontier: list[tuple[int, int]] = []
        for x, y in frontier:
            r, g, b, _ = px[x, y]
            luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
            if luma < 246.0:
                alpha_f = max(0.0, min(1.0, (luma - bg_luma) / max(1.0, 255.0 - bg_luma)))
                alpha_u8 = int(round(alpha_f * 255.0))
                if alpha_u8 <= 6:
                    opx[x, y] = (0, 0, 0, 0)
                else:
                    opx[x, y] = (255, 255, 255, alpha_u8)
                for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    if 0 <= nx < w and 0 <= ny < h:
                        nidx = ny * w + nx
                        if not exterior[nidx] and not seen_edge[nidx]:
                            seen_edge[nidx] = 1
                            next_frontier.append((nx, ny))
        frontier = next_frontier

    return out


def _star4_points(cx: float, cy: float, r_outer: float, r_inner: float) -> list[tuple[float, float]]:
    pts = []
    for i in range(8):
        ang = -math.pi / 2 + i * (math.pi / 4)
        r = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    return pts


def _rosette_points(
    cx: float, cy: float, r_outer: float, notches: int, tooth_depth: float
) -> list[tuple[float, float]]:
    pts = []
    total = notches * 2
    r_inner = r_outer - tooth_depth
    for i in range(total):
        ang = -math.pi / 2 + i * (2 * math.pi / total)
        r = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    return pts


def build_seal_png(sticker_img: Image.Image, variant: str = "carl", theme: str = "light") -> Image.Image:
    """
    Build canonical 512x512 serrated tax-stamp verification medallion (2x supersampled).
    """
    pal = PALETTES[(variant, theme)]
    meta = VARIANT_META[variant]

    # Guardrail: verify WCAG AA contrast (>= 4.5:1) on bottom ribbon and top pill
    ribbon_cr = contrast_ratio(pal["ribbon_fill"][:3], (255, 255, 255))
    if ribbon_cr < 4.5:
        raise ValueError(f"Ribbon contrast ratio {ribbon_cr:.2f} < 4.5:1 for {variant}/{theme}")
    ink_cr = contrast_ratio(pal["ink"][:3], pal["ground"][:3])
    if ink_cr < 7.0:
        raise ValueError(f"Top pill ink contrast ratio {ink_cr:.2f} < 7.0:1 for {variant}/{theme}")

    S = 2  # 2x supersampling -> 1024x1024 downsampled to 512x512 via LANCZOS
    W = H = 512 * S
    cx = cy = 256 * S

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    ground = pal["ground"]
    surface = pal["surface"]
    ink = pal["ink"]
    accent = pal["accent"]
    accent2 = pal["accent2"]
    ribbon_fill = pal["ribbon_fill"]
    rim_outline = pal["rim_outline"]

    # 1. Outer 36-tooth serrated tax-stamp rosette (rOuter=238, valley=222, toothDepth=16)
    rosette = _rosette_points(cx, cy, 238 * S, 36, 16 * S)
    draw.polygon(rosette, fill=accent)

    # 2. Inner verification ring band (r=210 ground, r=203 5px accent2, r=182 2.5px accent)
    r_band = 210 * S
    draw.ellipse([cx - r_band, cy - r_band, cx + r_band, cy + r_band], fill=ground)

    r_ring1 = 203 * S
    draw.ellipse(
        [cx - r_ring1, cy - r_ring1, cx + r_ring1, cy + r_ring1],
        outline=accent2,
        width=5 * S,
    )

    r_ring2 = 182 * S
    draw.ellipse(
        [cx - r_ring2, cy - r_ring2, cx + r_ring2, cy + r_ring2],
        outline=accent,
        width=int(2.5 * S),
    )

    # 3. 6 perimeter 4-point stars along the open left/right ring arcs at r=192.5
    #    clock angles i in {0, 1, 5, 6, 7, 11} (2, 3, 4, 8, 9, 10 o'clock — zero clipping)
    for i in (0, 1, 5, 6, 7, 11):
        ang = i * (2 * math.pi / 12)
        sx = cx + math.cos(ang) * (192.5 * S)
        sy = cy + math.sin(ang) * (192.5 * S)
        star_col = accent2 if i in (0, 6) else accent
        draw.polygon(_star4_points(sx, sy, 8.0 * S, 2.8 * S), fill=star_col)

    # 4. Centerpiece circular portrait medallion (r=156 surface fill)
    med_cx, med_cy = cx, 256 * S
    r_med = 156 * S
    draw.ellipse(
        [med_cx - r_med, med_cy - r_med, med_cx + r_med, med_cy + r_med],
        fill=surface,
    )

    # Clip canonical comic-ink die-cut sticker portrait cleanly inside r=150 and alpha-composite
    # over the themed `surface` fill (preserving dark slate in dark mode & warm parchment in light mode).
    bbox = sticker_img.getbbox()
    cropped_sticker = sticker_img.crop(bbox) if bbox else sticker_img
    max_side = max(cropped_sticker.width, cropped_sticker.height)
    target_box = int((264 if variant == "clara" else 270) * S)
    scale = target_box / float(max(1, max_side))
    new_w = max(1, int(round(cropped_sticker.width * scale)))
    new_h = max(1, int(round(cropped_sticker.height * scale)))
    char_resized = cropped_sticker.resize((new_w, new_h), Image.Resampling.LANCZOS)

    r_clip = 150 * S
    portrait_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    px_off = int(round(med_cx - new_w / 2.0 + (2 * S if variant == "clara" else 0)))
    py_off = int(round(med_cy - new_h / 2.0 + (-2 * S if variant == "clara" else 1 * S)))
    portrait_layer.alpha_composite(char_resized, (px_off, py_off))

    clip_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(clip_mask).ellipse(
        [med_cx - r_clip, med_cy - r_clip, med_cx + r_clip, med_cy + r_clip],
        fill=255,
    )
    r_ch, g_ch, b_ch, a_ch = portrait_layer.split()
    clipped_alpha = Image.composite(a_ch, Image.new("L", (W, H), 0), clip_mask)
    clipped_portrait = Image.merge("RGBA", (r_ch, g_ch, b_ch, clipped_alpha))
    img.alpha_composite(clipped_portrait)

    # Crisp 4.5px primary-accent outer rim + subtle 1.5px inner hairline
    draw.ellipse(
        [med_cx - r_med, med_cy - r_med, med_cx + r_med, med_cy + r_med],
        outline=accent,
        width=int(4.5 * S),
    )
    r_inner_rim = 149 * S
    draw.ellipse(
        [med_cx - r_inner_rim, med_cy - r_inner_rim, med_cx + r_inner_rim, med_cy + r_inner_rim],
        outline=rim_outline,
        width=int(1.5 * S),
    )

    # 5. Top Identity Pill: x=103..409 (w=306, h=40, rx=20), y=54..94
    top_w, top_h = 306 * S, 40 * S
    top_x = cx - top_w // 2
    top_y = 54 * S
    draw.rounded_rectangle(
        [top_x, top_y, top_x + top_w, top_y + top_h],
        radius=20 * S,
        fill=ground,
        outline=accent,
        width=3 * S,
    )
    f_top = load_mono_font(15 * S, bold=True)
    top_label = f"PACEMAKER · {meta['codename']}"
    tb = draw.textbbox((0, 0), top_label, font=f_top)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    draw.text(
        (cx - tw / 2.0 - tb[0], top_y + (top_h - th) / 2.0 - tb[1]),
        top_label,
        fill=ink,
        font=f_top,
    )

    # 6. Bottom Verification Ribbon Pill: x=100..412 (w=312, h=44, rx=22), y=406..450
    bot_w, bot_h = 312 * S, 44 * S
    bot_x = cx - bot_w // 2
    bot_y = 406 * S
    draw.rounded_rectangle(
        [bot_x, bot_y, bot_x + bot_w, bot_y + bot_h],
        radius=22 * S,
        fill=ribbon_fill,
        outline=ground,
        width=int(3.5 * S),
    )
    f_bot = load_mono_font(16 * S, bold=True)
    bot_label = "4-GATE VERIFIED"
    bb = draw.textbbox((0, 0), bot_label, font=f_bot)
    bw, bh = bb[2] - bb[0], bb[3] - bb[1]
    check_w = 14 * S
    star_w = 14 * S
    gap = 11 * S
    total_w = check_w + gap + bw + gap + star_w
    start_x = cx - total_w / 2.0
    mid_y = bot_y + bot_h / 2.0

    # Geometric vector checkmark (left)
    ck_x = start_x
    draw.line(
        [
            (ck_x, mid_y + 1.0 * S),
            (ck_x + 4.5 * S, mid_y + 5.5 * S),
            (ck_x + 13.0 * S, mid_y - 5.5 * S),
        ],
        fill=(255, 255, 255, 255),
        width=int(2.8 * S),
        joint="curve",
    )
    # Centered label
    text_x = start_x + check_w + gap
    draw.text(
        (text_x - bb[0], mid_y - bh / 2.0 - bb[1]),
        bot_label,
        fill=(255, 255, 255, 255),
        font=f_bot,
    )
    # Geometric vector 4-point star (right)
    star_cx = text_x + bw + gap + star_w / 2.0
    draw.polygon(_star4_points(star_cx, mid_y, 7.2 * S, 2.5 * S), fill=(255, 255, 255, 255))

    return img.resize((512, 512), Image.Resampling.LANCZOS)


def png_to_data_uri(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def wrap_svg_with_png(png_img: Image.Image, width: int, height: int, title: str, aria: str) -> str:
    uri = png_to_data_uri(png_img)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label={quoteattr(aria)}>\n'
        f"  <title>{escape(title)}</title>\n"
        f'  <image href="{uri}" x="0" y="0" width="{width}" height="{height}"/>\n'
        f"</svg>\n"
    )
    # Fail-closed XML well-formedness validation
    ET.fromstring(svg)
    return svg


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)

    # 1. Extract canonical transparent die-cut sticker portraits
    stickers: dict[str, Image.Image] = {}
    for variant, meta in VARIANT_META.items():
        src_path = ASSETS / meta["source"]
        if not src_path.exists():
            raise SystemExit(f"Missing canonical portrait source: {src_path}")
        sticker = extract_sticker_from_dark_portrait(src_path)
        sticker.save(ASSETS / meta["sticker"], format="PNG", optimize=True)
        stickers[variant] = sticker

    # 2. Build 512x512 serrated tax-stamp verification seals for Carl & Clara in Light & Dark
    seals: dict[tuple[str, str], tuple[Image.Image, str]] = {}
    for variant in ("carl", "clara"):
        meta = VARIANT_META[variant]
        for theme in ("light", "dark"):
            theme_label = "Light" if theme == "light" else "Dark"
            png_img = build_seal_png(stickers[variant], variant=variant, theme=theme)
            title = f"PaceMaker ({meta['title_name']}) Verification Seal — 4-Gate Verified ({theme_label})"
            aria = (
                f"PaceMaker {meta['title_name']} 512x512 serrated verification seal ({theme_label}): "
                "Reproducible-Receipt, Inflection-Verified, Privacy-Closed, Quality-Guarded"
            )
            svg_text = wrap_svg_with_png(png_img, 512, 512, title, aria)
            seals[(variant, theme)] = (png_img, svg_text)

    # 3. Write all required files following Light-Identity + Dual-Variant polarity contract:
    #    - Default (Carl): seal.{png,svg} = LIGHT, seal-light.{png,svg} = LIGHT, seal-dark.{png,svg} = DARK
    #    - Carl variant:   seal-carl.{png,svg} = LIGHT, seal-carl-light.{png,svg} = LIGHT, seal-carl-dark.{png,svg} = DARK
    #    - Clara variant:  seal-clara.{png,svg} = LIGHT, seal-clara-light.{png,svg} = LIGHT, seal-clara-dark.{png,svg} = DARK
    outputs = [
        ("seal", "carl", "light"),
        ("seal-light", "carl", "light"),
        ("seal-dark", "carl", "dark"),
        ("seal-carl", "carl", "light"),
        ("seal-carl-light", "carl", "light"),
        ("seal-carl-dark", "carl", "dark"),
        ("seal-clara", "clara", "light"),
        ("seal-clara-light", "clara", "light"),
        ("seal-clara-dark", "clara", "dark"),
    ]

    for stem, variant, theme in outputs:
        png_img, svg_text = seals[(variant, theme)]
        png_img.save(ASSETS / f"{stem}.png", format="PNG", optimize=True)
        (ASSETS / f"{stem}.svg").write_text(svg_text, encoding="utf-8")

    print(
        f"Built PaceMaker canonical 512x512 serrated tax-stamp verification seals: "
        f"{len(outputs)} PNG/SVG pairs + 2 die-cut stickers."
    )


if __name__ == "__main__":
    main()
