"""Pixel theme for ui_build.py: square, flat, bevel-stripped, stud-textured, pixel font.

WHY THIS EXISTS. 2026-10-11, Chop for Eggs: the user directed a PIXEL-FONT GUI
(Roblox Arcade / PressStart2P text, square corners, hard square outlines, flat
fills with a 1-bit bevel - a light strip on top and a dark strip at the bottom -
no smooth gradients, and a tiled stud texture over every panel and button).
The default emitter builds the rounded, top-lit gradient "depth stack", which is
the opposite look, and hand-writing .model.json would break the skill's rule that
the PNG, the .model.json and the Luau all come from ONE resolved tree. So the
pixel look is a THEME OPTION here, switched on by `"style": "pixel"` in any theme
file, and both halves (renderer and emitter) read the same numbers from it.

Theme keys read here (all optional except style):
    style       "pixel"
    font        "Arcade" (emits the PressStart2P family - Enum.Font.Arcade's face)
    stroke      outer UIStroke thickness, Miter joins, ApplyStrokeMode Border
    textStroke  text UIStroke thickness, Contextual (strokes the glyphs, not the box)
    panelAlpha  BackgroundTransparency of a panel face (buttons are opaque)
    bevel       {"panel": {light, lightPx, dark, darkPx}, "button": {...}}
                light/dark are BackgroundTransparency of a white / black strip
    studs       {"image", "bank", "tile", "panel", "button"}: a tiled ImageLabel
                over the face, ImageTransparency panel/button. The image id is a
                Content property, which the .model.json does not carry (see
                strip_content_for_rojo), so the node also carries the attribute
                Icon=<bank> and the game resolves it at runtime from a bank.

THE PREVIEW FONT IS AN APPROXIMATION. No pixel TTF ships with the skill, so the
PNG draws a built-in 5x7 bitmap face on PressStart2P's metric: monospace, one em
advance per character. Measurement (text_fit) uses that same metric, which is the
real PressStart2P advance, so fit numbers are honest even where glyph shapes are
not. Studio is the truth for glyph shapes.

LAYOUT TRAP, handled the same way patterns are: the bevel strips and stud overlay
are GuiObjects, so any panel or button with content moves that content into a
transparent "Content" frame (ZIndex above the decorations). Controllers find
children recursively.
"""

from __future__ import annotations

from PIL import Image, ImageDraw

# --------------------------------------------------------------------- bitmap font
# 5 columns x 7 rows per glyph. Lowercase renders as uppercase (Arcade is caps-led).
_G = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "J": ["00111", "00010", "00010", "00010", "00010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "10101", "01010"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11111", "00010", "00100", "00010", "00001", "10001", "01110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    " ": ["00000"] * 7,
    "$": ["00100", "01111", "10100", "01110", "00101", "11110", "00100"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    ",": ["00000", "00000", "00000", "00000", "01100", "00100", "01000"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    "/": ["00001", "00001", "00010", "00100", "01000", "10000", "10000"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    "+": ["00000", "00100", "00100", "11111", "00100", "00100", "00000"],
    "!": ["00100", "00100", "00100", "00100", "00100", "00000", "00100"],
    "?": ["01110", "10001", "00001", "00010", "00100", "00000", "00100"],
    "&": ["01100", "10010", "10100", "01000", "10101", "10010", "01101"],
    "(": ["00010", "00100", "01000", "01000", "01000", "00100", "00010"],
    ")": ["01000", "00100", "00010", "00010", "00010", "00100", "01000"],
    "%": ["11000", "11001", "00010", "00100", "01000", "10011", "00011"],
    "'": ["00100", "00100", "01000", "00000", "00000", "00000", "00000"],
    "<": ["00010", "00100", "01000", "10000", "01000", "00100", "00010"],
    ">": ["01000", "00100", "00010", "00001", "00010", "00100", "01000"],
    "=": ["00000", "00000", "11111", "00000", "11111", "00000", "00000"],
    "#": ["01010", "01010", "11111", "01010", "11111", "01010", "01010"],
    "_": ["00000", "00000", "00000", "00000", "00000", "00000", "11111"],
}
ADVANCE = 1.0  # PressStart2P: every glyph advances one em
INK = 7 / 8    # glyph ink height as a fraction of the em



# Default stud tile, px at the reference resolution. Was 32: a user found the studs too small
# to read as LEGO bricks (Chop for Eggs, 2026-10-13), so 64 is the default now.
STUD_TILE = 64

def text_width(txt: str, size: float, sw: float) -> float:
    return len(txt) * size * ADVANCE + 2 * sw


def ink_height(size: float, sw: float) -> float:
    return size * INK + 2 * sw


def wrap_lines(txt: str, size: float, avail_w: float, sw: float) -> list[str]:
    lines, cur = [], ""
    for word in txt.split():
        trial = f"{cur} {word}".strip()
        if cur and text_width(trial, size, sw) > avail_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def fit(txt: str, font_size: int, box, sw: float, floor: int = 6, wrap: bool = False,
        line_h: float = 1.08) -> int:
    """Largest size <= font_size that fits, mirroring ui_build.fit_text_size:
    the available width is the box less 2*stroke, and the measured run carries
    its own 2*stroke, exactly as the TTF path measures a stroked bbox."""
    w, h = box
    avail = max(1, w - 2 * sw)
    size = int(font_size)
    while size > floor:
        if wrap:
            lines = wrap_lines(txt, size, avail, sw)
            widest = max(text_width(ln, size, sw) for ln in lines)
            tall = size * line_h * (len(lines) - 1) + ink_height(size, sw)
            if widest <= avail and tall <= h:
                break
        elif text_width(txt, size, sw) <= avail and ink_height(size, sw) <= h:
            break
        size -= 1
    return max(floor, size)


def _glyph(ch: str):
    return _G.get(ch.upper()) or _G["?"]


def draw_run(img: Image.Image, txt: str, x: float, y: float, size: float,
             fill, sw: float, stroke_fill):
    """Draw one line with its ink box's top-left at (x, y) (stroke included)."""
    d = ImageDraw.Draw(img)
    u = size / 8.0
    gx0 = (size - 5 * u) / 2  # centre the 5-wide glyph in its em cell

    def cells():
        for i, ch in enumerate(txt):
            rows = _glyph(ch)
            cx = x + sw + i * size * ADVANCE + gx0
            for r, row in enumerate(rows):
                for c, bit in enumerate(row):
                    if bit == "1":
                        yield cx + c * u, y + sw + r * u

    pts = list(cells())
    e = max(0.0, u - 1)  # Pillow rejects x1 < x0, so a sub-pixel cell is one pixel
    if sw > 0:
        for px, py in pts:
            d.rectangle([px - sw, py - sw, px + e + sw, py + e + sw], fill=stroke_fill)
    for px, py in pts:
        d.rectangle([px, py, px + e, py + e], fill=fill)


def draw_text(img, s, box, theme, palette, B):
    """Pixel replacement for ui_build._text (same box/align/wrap semantics)."""
    x, y, w, h = box
    txt = str(s.get("text", ""))
    if not txt:
        return
    size = int(h * s.get("textScale", 0.62))
    if size < 6:
        return
    colour = B.resolve_colour(s.get("textColour", "#FFFFFF"), palette)[1]
    sw = int(round(s.get("textStroke", theme["textStroke"]) * B.SS))
    outline = B.hex_rgb(theme["outline"])
    wrap = bool(s.get("wrap"))
    size = fit(txt, size, (w, h), sw, wrap=wrap, line_h=B.LINE_H)
    lines = wrap_lines(txt, size, max(1, w - 2 * sw), sw) if wrap else [txt]
    block = size * B.LINE_H * (len(lines) - 1) + ink_height(size, sw)
    top = y + (h - block) / 2
    align = s.get("align", "center")
    for i, ln in enumerate(lines):
        tw = text_width(ln, size, sw)
        tx = {"center": x + (w - tw) / 2, "left": x, "right": x + w - tw}[align]
        draw_run(img, ln, tx, top + i * size * B.LINE_H, size, colour, sw, outline)


# --------------------------------------------------------------------- render

def _overlay(img, rect, colour, alpha):
    x, y, w, h = (int(round(v)) for v in rect)
    if w <= 0 or h <= 0 or alpha <= 0:
        return
    layer = Image.new("RGBA", (w, h), tuple(colour) + (int(255 * alpha),))
    img.alpha_composite(layer, (max(0, x), max(0, y)))


def _studs(img, rect, tile, opacity):
    """Preview stud tile: a raised round stud per tile, lit top-left."""
    x, y, w, h = (int(round(v)) for v in rect)
    if w <= 0 or h <= 0 or opacity <= 0:
        return
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    t = max(4, int(tile))
    a_hi, a_lo = int(255 * opacity), int(255 * opacity)
    r = t * 0.30
    for ty in range(0, h, t):
        for tx in range(0, w, t):
            cx, cy = tx + t / 2, ty + t / 2
            d.ellipse([cx - r + 1, cy - r + 1, cx + r + 1, cy + r + 1], fill=(0, 0, 0, a_lo))
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, a_hi // 2))
            d.arc([cx - r, cy - r, cx + r, cy + r], 160, 290, fill=(255, 255, 255, a_hi), width=max(1, t // 16))
    img.alpha_composite(layer, (x, y))


def draw_node(img, node, theme, palette, B) -> bool:
    """Draw a panel/button/frame in the pixel style. Returns False if not handled."""
    s = node.spec
    kind = s.get("type", "frame")
    if kind not in ("panel", "button", "frame"):
        return False
    x, y, w, h = (v * B.SS for v in node.rect)
    if w <= 0 or h <= 0:
        return True
    if kind == "frame" and (s.get("transparent") or not s.get("colour")):
        return True
    col = B.resolve_colour(s.get("colour", "panel"), palette)[1]
    if kind == "panel":
        alpha = float(s.get("alpha", theme.get("panelAlpha", 0.0)))
    else:
        alpha = float(s.get("alpha", 0.0))
    _overlay(img, (x, y, w, h), col, 1 - alpha)
    decorate = kind in ("panel", "button") or s.get("bevel")
    if decorate:
        role = "button" if kind == "button" else "panel"
        st = theme.get("studs") or {}
        if st:
            _studs(img, (x, y, w, h), st.get("tile", STUD_TILE) * B.SS, 1 - float(st.get(role, 0.7)))
        bv = (theme.get("bevel") or {}).get(role)
        if bv:
            lp, dp = bv.get("lightPx", 3) * B.SS, bv.get("darkPx", 3) * B.SS
            _overlay(img, (x, y, w, lp), (255, 255, 255), 1 - float(bv.get("light", 0.85)))
            _overlay(img, (x, y + h - dp, w, dp), (0, 0, 0), 1 - float(bv.get("dark", 0.7)))
    if s.get("outline", True):
        # UIStroke Border draws OUTSIDE the box; Miter keeps the corners square.
        sw = s.get("stroke", theme["stroke"]) * B.SS
        d = ImageDraw.Draw(img)
        d.rectangle([x - sw, y - sw, x + w + sw - 1, y + h + sw - 1],
                    outline=B.hex_rgb(theme["outline"]), width=max(1, int(sw)))
    if kind == "button" and str(s.get("text", "")):
        draw_text(img, {**s, "align": "center"}, (x, y, w, h), theme, palette, B)
    return True


# --------------------------------------------------------------------- emit

def font_face():
    return {"Font": {"family": "rbxasset://fonts/families/PressStart2P.json",
                     "weight": "Regular", "style": "Normal"}}


def _stroke(B, thickness, theme, mode):
    return B.instance("Stroke", "UIStroke", {
        "Thickness": thickness, "ApplyStrokeMode": mode, "LineJoinMode": "Miter",
        "Color": B.col3(B.hex_rgb(theme["outline"]))})


def _text_props(B, spec, theme, palette, text):
    return {"BackgroundTransparency": 1, "Text": str(text), "TextScaled": True,
            "FontFace": font_face(),
            "TextColor3": B.col3(B.resolve_colour(spec.get("textColour", "#FFFFFF"), palette)[1]),
            "TextXAlignment": {"center": "Center", "left": "Left",
                               "right": "Right"}[spec.get("align", "center")],
            **({"TextWrapped": True} if spec.get("wrap") else {})}


def _decor(B, theme, role, z):
    out = []
    st = theme.get("studs") or {}
    if st:
        out.append(B.instance("Studs", "ImageLabel", {
            "Size": {"UDim2": [[1, 0], [1, 0]]}, "BackgroundTransparency": 1,
            "ZIndex": z + 1, "Image": st.get("image", ""), "ScaleType": "Tile",
            "TileSize": {"UDim2": [[0, int(st.get("tile", STUD_TILE))], [0, int(st.get("tile", STUD_TILE))]]},
            "ImageTransparency": float(st.get(role, 0.7))},
            attributes={"Icon": st.get("bank", "studs")}))
    bv = (theme.get("bevel") or {}).get(role)
    if bv:
        lp, dp = int(bv.get("lightPx", 3)), int(bv.get("darkPx", 3))
        out.append(B.instance("BevelLight", "Frame", {
            "Size": {"UDim2": [[1, 0], [0, lp]]}, "BorderSizePixel": 0, "ZIndex": z + 1,
            "BackgroundColor3": B.col3((255, 255, 255)),
            "BackgroundTransparency": float(bv.get("light", 0.85))}))
        out.append(B.instance("BevelDark", "Frame", {
            "Size": {"UDim2": [[1, 0], [0, dp]]}, "Position": {"UDim2": [[0, 0], [1, -dp]]},
            "BorderSizePixel": 0, "ZIndex": z + 1, "BackgroundColor3": B.col3((0, 0, 0)),
            "BackgroundTransparency": float(bv.get("dark", 0.7))}))
    return out


def emit(spec, theme, palette, counter, B):
    """Pixel emitter. Returns a list of nodes, or None to fall through."""
    kind = spec.get("type", "frame")
    if kind not in ("label", "panel", "button", "frame"):
        return None
    if kind == "frame" and not spec.get("scroll") and (spec.get("transparent") or not spec.get("colour")) \
            and not spec.get("children"):
        return None
    counter[0] += 1
    name = spec.get("name") or f"{kind.capitalize()}{counter[0]}"
    size, pos = spec.get("size", [1, 0, 1, 0]), spec.get("pos", [0, 0, 0, 0])
    z = int(spec.get("z", 1))
    base = {"Size": B.udim2_tag(size), "Position": B.udim2_tag(pos),
            "AnchorPoint": {"Vector2": spec.get("anchor", [0, 0])}, "ZIndex": z}
    if float(spec.get("rotation", 0) or 0):
        base["Rotation"] = float(spec["rotation"])
    if spec.get("visible") is False:
        base["Visible"] = False

    kids = []
    for order, k in enumerate(spec.get("children") or []):
        made = B.to_instances(k, theme, palette, counter)
        if made and spec.get("layout"):
            made[0].setdefault("properties", {})["LayoutOrder"] = order
        kids.extend(made)
    if spec.get("layout"):
        kids.insert(0, B._layout_instance(spec["layout"]))
    if spec.get("padding"):
        p = {"UDim": [0, int(spec["padding"])]}
        kids.insert(0, B.instance("Padding", "UIPadding", {
            "PaddingTop": p, "PaddingBottom": p, "PaddingLeft": p, "PaddingRight": p}))
    attrs = dict(spec.get("attributes") or {})

    if kind == "label":
        ts = spec.get("textStroke", theme["textStroke"])
        return [B.instance(name, "TextLabel", {**base, **_text_props(B, spec, theme, palette, spec.get("text", ""))},
                           ([_stroke(B, ts, theme, "Contextual")] if ts else []) + B._text_cap(spec) + kids,
                           attributes=attrs or None)]

    if kind == "frame" and spec.get("scroll"):
        return [B.instance(name, "ScrollingFrame", {
            **base, "BackgroundTransparency": 1, "BorderSizePixel": 0,
            "ScrollBarThickness": int(spec.get("scrollBar", 8)),
            "ScrollBarImageColor3": B.col3((255, 255, 255)),
            "ScrollingDirection": "Y", "AutomaticCanvasSize": "Y",
            "CanvasSize": {"UDim2": [[0, 0], [0, 0]]}}, kids, attributes=attrs or None)]

    if kind == "frame":
        if spec.get("transparent") or not spec.get("colour"):
            return [B.instance(name, "Frame", {**base, "BackgroundTransparency": 1}, kids,
                               attributes=attrs or None)]
        col = B.resolve_colour(spec["colour"], palette)[1]
        props = {**base, "BackgroundColor3": B.col3(col), "BorderSizePixel": 0,
                 "BackgroundTransparency": float(spec.get("alpha", 0))}
        extra = [_stroke(B, spec.get("stroke", theme["stroke"]), theme, "Border")] \
            if spec.get("outline", True) else []
        return [B.instance(name, "Frame", props, extra + kids, attributes=attrs or None)]

    col = B.resolve_colour(spec.get("colour", "panel"), palette)[1]
    role = "button" if kind == "button" else "panel"
    deco = [_stroke(B, theme["stroke"], theme, "Border")] + _decor(B, theme, role, z)
    content = []
    if kids:
        content = [B.instance("Content", "Frame", {
            "Size": {"UDim2": [[1, 0], [1, 0]]}, "BackgroundTransparency": 1,
            "ZIndex": z + 2}, kids)]

    if kind == "panel":
        alpha = float(spec.get("alpha", theme.get("panelAlpha", 0.0)))
        return [B.instance(name, "Frame", {
            **base, "BackgroundColor3": B.col3(col), "BorderSizePixel": 0,
            "BackgroundTransparency": alpha}, deco + content, attributes=attrs or None)]

    # button: the named TextButton IS the face, so a controller's
    # BackgroundColor3 write lands on what the player sees (no wrapper box).
    caption = []
    if str(spec.get("text", "")):
        ts = spec.get("textStroke", theme["textStroke"])
        caption = [B.instance(spec.get("captionName", "Label"), "TextLabel", {
            "Size": {"UDim2": [[1, 0], [1, 0]]}, "ZIndex": z + 3,
            **_text_props(B, {**spec, "align": "center"}, theme, palette, spec["text"])},
            ([_stroke(B, ts, theme, "Contextual")] if ts else []) + B._text_cap(spec))]
    attrs.update(B.motion_attrs(spec))
    if spec.get("opens"):
        attrs["OpensPage"] = spec["opens"]
    if spec.get("closes"):
        attrs["ClosesPage"] = True
    return [B.instance(name, "TextButton", {
        **base, "BackgroundColor3": B.col3(col), "BorderSizePixel": 0,
        "AutoButtonColor": True, "Text": "",
        **({"BackgroundTransparency": float(spec["alpha"])} if spec.get("alpha") else {})},
        deco + content + caption, attributes=attrs or None)]
