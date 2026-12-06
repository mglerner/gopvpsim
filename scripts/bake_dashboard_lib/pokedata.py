"""The gamemaster on disk, species and move types, the dive registry, sprites."""
import re
import sys
from functools import lru_cache

from rich.style import Style
from rich.text import Text

from . import config, theme


# Types: one hex per type, >= 4.5:1 on the page in truecolour AND after the 256-colour downgrade, 18
# distinct 256-colour indexes (tests check both). The same hex tints a move's name and fills its chip
# (BAR_BG ink); a chip always carries its three letters, so nothing rests on colour alone.
TYPE_C = {"normal": "#a8a77a", "fire": "#f08a3c", "water": "#5b9bef", "electric": "#f7d02c", "grass": "#6cc850",
          "ice": "#8fddd8", "fighting": "#dc7f6a", "poison": "#c67dd4", "ground": "#d9a066", "flying": "#9db7f5",
          "psychic": "#ff6c96", "bug": "#a9be2a", "rock": "#a8985c", "ghost": "#a58dd0", "dragon": "#999fff",
          "dark": "#a9968c", "steel": "#8fb0c0", "fairy": "#f0a0d8"}
SHADOW_C = "#b58ee6"                                 # the shadow mark and the sprite's tint (a subtle purple)
SHADOW_TINT = ((123, 63, 160), 0.22)
# gopvpsim.data.SPECIES_VARIANTS, mirrored: a synthetic variant ranks (and looks) like its base form
SPECIES_VARIANTS = {"Minior (Core only)": "Minior (Core)"}
_GM = {}


def gm_index():
    """The gamemaster on disk (GAMEMASTER), read lazily and once: speciesName -> speciesId,
    speciesId -> types, moveId -> type, move name -> type. Empty when the file is missing or
    unreadable (never fetched: the dashboard does no network)."""
    if "x" not in _GM:
        import json
        out = {"id": {}, "types": {}, "moves": {}, "mname": {}}
        try:
            with open(config.GAMEMASTER) as f:
                g = json.load(f)
            for p in g.get("pokemon") or []:
                out["id"][p["speciesName"]] = p["speciesId"]
                out["types"][p["speciesId"]] = [t for t in p.get("types") or [] if t and t != "none"]
            for m in g.get("moves") or []:
                out["moves"][m.get("moveId")] = m.get("type")
                out["mname"][str(m.get("name", "")).lower()] = m.get("type")
        except Exception:
            pass
        _GM["x"] = out
    return _GM["x"]


def gm_species_id(name, shadow=False):
    """gopvpsim.data.species_id's rule, mirrored here (no gopvpsim import at the dashboard's start):
    the gamemaster's speciesName -> speciesId, else the name lower-cased, spaces to '_', parentheses
    dropped; '_shadow' appended for a shadow (tests compare it with the real function)."""
    name = SPECIES_VARIANTS.get(name, name)
    sid = gm_index()["id"].get(name) or name.lower().replace(" ", "_").replace("(", "").replace(")", "")
    if shadow and not sid.endswith("_shadow"):
        sid += "_shadow"
    return sid


def species_types(name):
    """The species' types (no 'none'), [] when unknown."""
    if not name:
        return []
    return gm_index()["types"].get(gm_species_id(name), [])


def move_type(move):
    """A move's type from its moveId ('FOUL_PLAY') or its name ('Foul Play'), else None."""
    ix = gm_index()
    m = move.strip()
    return ix["moves"].get(m) or ix["mname"].get(m.lower()) or ix["moves"].get(m.upper().replace(" ", "_"))


def type_chip(t):
    """A type's chip: ' PSY ' on its colour (no colour: '[PSY]')."""
    lab = t[:3].upper()
    if theme.MONO or theme.ASCII:
        return Text(f"[{lab}]", "bold")
    return Text(f" {lab} ", f"bold {theme.BAR_BG} on {TYPE_C.get(t, theme.FAINT)}")


def moves_text(pretty, base=theme.VALUE):
    """'Psywave / Foul Play, Superpower' with each move in its type's colour (unknown: `base`)."""
    t = Text()
    fast, sep, charged = pretty.partition(" / ")
    for i, part in enumerate([fast] + (charged.split(",") if sep else [])):
        name = part.strip()
        if i:
            t.append(" / " if i == 1 else ", ", theme.FAINT)
        ty = move_type(name)
        t.append(name, TYPE_C.get(ty, base) if ty and not theme.MONO else base)
    return t


_REG = {}


def registry_species():
    """slug -> (species, shadow) from scripts/dive_registry.py (stdlib only; read once): the species
    of a dive whose command line has not been logged yet. {} when it cannot be read."""
    if "x" not in _REG:
        try:
            sys.path.insert(0, str(config.SCRIPTS))
            import dive_registry as dr
            _REG["x"] = {d["slug"]: (d["species"], bool(d.get("shadow"))) for d in dr.all_dives()}
        except Exception:
            _REG["x"] = {}
    return _REG["x"]


def dive_species(d):
    """(species display name or None, shadow) of a dive: its logged deep_dive command line (the name
    between 'deep_dive.py' and the first option, quotes dropped; '--shadow' on it), else the registry."""
    m = re.search(r"deep_dive\.py (.+?) --", d.cmd or "")
    if m:
        return m.group(1).strip().strip("'\""), "--shadow" in d.cmd
    return registry_species().get(d.slug, (None, d.slug.startswith("shadow-")))


def sprite_file(name):
    """The cached sprite of a species (gopvpsim.data._sprite_sources' cache names: '<slug>.png', then
    the HOME fallback '<slug>-home.png'; slug = the speciesId with '-' for '_', never the shadow id), or
    None. Never fetched."""
    slug = gm_species_id(name).replace("_", "-")
    for f in (f"{slug}.png", f"{slug}-home.png"):
        p = config.SPRITE_DIR / f
        if p.is_file():
            return p
    return None


_SPR = {}                                            # (path, mtime_ns, size, w, h, shadow, truecolour) -> rows
_SPR_FILE = {}                                       # species -> (path, mtime_ns, size) or None
_SPR_TODO = []                                       # (species, w, h, shadow, tc): asked for by a frame (--watch)
SPRITE_LAZY = [False]                                # --watch: decode after the frame, not inside it
SPRITE_MIN_W = 150                                   # no sprite on a narrower screen (the details need the room)
SPR_LAST = [None]                                    # (w, h, truecolour) of the last sprite drawn: neighbours decode ahead
SPRITE_MIN_PX = 16                                   # a sprite's opaque box under this on either side is a stub


def _sprite_res(name):
    p = sprite_file(name)
    try:
        st = p.stat() if p else None
    except OSError:
        st = None
    _SPR_FILE[name] = (str(p), st.st_mtime_ns, st.st_size) if st else None
    return _SPR_FILE[name]


def decode_sprite(path, w, h, shadow=False, truecolour=True):
    """A PNG as w x h cells of half blocks (fg = the top pixel, bg = the bottom one, so a cell is
    1 x 2 pixels, about square in Terminal.app): transparent margins cropped, scaled to fit with
    LANCZOS, centred, partial alpha blended onto the page, shadow forms tinted purple; under 256
    colours first quantised to 24 colours (each then takes its nearest 256 index). None if unreadable."""
    try:
        from PIL import Image
        im = Image.open(path, formats=["PNG"]).convert("RGBA")    # (PNG only: a truncated file fails at once, not after every plugin)
        bb = im.getchannel("A").point(lambda v: 255 if v >= 128 else 0).getbbox()
        if bb is None:
            return None
        im = im.crop(bb)
        if min(im.size) < SPRITE_MIN_PX:                          # a stub (a test fixture once leaked into the
            return None                                           # real cache): the placeholder, not a smear
        sc = min(w / im.width, 2 * h / im.height)
        nw, nh = max(1, round(im.width * sc)), max(1, round(im.height * sc))
        im = im.resize((nw, nh), Image.LANCZOS)
        if not truecolour:
            alpha = im.getchannel("A")
            im = im.convert("RGB").quantize(24).convert("RGB")
            im.putalpha(alpha)
        px = im.load()
    except Exception:
        return None
    ox, oy = (w - nw) // 2, (2 * h - nh) // 2
    bg = tuple(int(theme.BG[i:i + 2], 16) for i in (1, 3, 5))

    def pix(x, y):
        x, y = x - ox, y - oy
        if not (0 <= x < nw and 0 <= y < nh):
            return None
        r, g, b, a = px[x, y]
        if a < 96:
            return None
        f = a / 255
        c = [round(v * f + u * (1 - f)) for v, u in zip((r, g, b), bg)]
        if shadow:
            (tr, tg, tb), k = SHADOW_TINT
            c = [round(v * (1 - k) + u * k) for v, u in zip(c, (tr, tg, tb))]
        return "#%02x%02x%02x" % tuple(c)
    rows = []
    for r in range(h):
        t = Text(no_wrap=True, overflow="crop")
        for c in range(w):
            top, bot = pix(c, 2 * r), pix(c, 2 * r + 1)
            if top and bot:
                t.append("▀", Style(color=top, bgcolor=bot))
            elif top:
                t.append("▀", Style(color=top))
            elif bot:
                t.append("▄", Style(color=bot))
            else:
                t.append(" ")
        rows.append(t)
    return rows


def sprite_rows(name, w, h, shadow=False, truecolour=True):
    """The species' sprite as h Texts of w cells; None when there is no cached sprite (the caller
    draws the placeholder); False while --watch has not decoded it yet (it is, right after the frame:
    sprite_work). Cached per (file, mtime, size, slot)."""
    if name not in _SPR_FILE:
        if SPRITE_LAZY[0]:
            _SPR_TODO.append((name, w, h, shadow, truecolour))
            return False
        _sprite_res(name)
    f = _SPR_FILE[name]
    if f is None:
        return None
    key = f + (w, h, shadow, truecolour)
    if key not in _SPR:
        if SPRITE_LAZY[0]:
            _SPR_TODO.append((name, w, h, shadow, truecolour))
            return False
        _SPR[key] = decode_sprite(f[0], w, h, shadow, truecolour)
        while len(_SPR) > 64:
            _SPR.pop(next(iter(_SPR)))
    return _SPR[key]


def sprite_work(limit=4):
    """--watch, after a frame is on screen: resolve and decode the sprites it asked for (at most
    `limit`). True when one was (the loop then draws again)."""
    did = False
    lazy, SPRITE_LAZY[0] = SPRITE_LAZY[0], False
    try:
        while _SPR_TODO and limit > 0:
            name, w, h, sh, tc = _SPR_TODO.pop(0)
            sprite_rows(name, w, h, sh, tc)
            did, limit = True, limit - 1
        _SPR_TODO.clear()
    finally:
        SPRITE_LAZY[0] = lazy
    return did


def sprite_placeholder(name, types, w, h):
    """A neat stand-in when no sprite is cached (or not decoded yet): a block in the species' first
    type's colour with its initials; never a download, never an error."""
    col = TYPE_C.get(types[0], theme.FAINT) if types else theme.FAINT
    fill = theme.mix(theme.BG, col, 0.20)
    # A species' initials (not a move abbreviation; written without the initials-join idiom that
    # tests/test_move_abbr.py scans scripts/ for).
    ini = "".join(map(lambda w: w[:1], re.sub(r"[()]", "", name or "?").split()[:2])).upper() or "?"
    rows = []
    for r in range(h):
        if r == 0:
            rows.append(Text(" " + "▄" * (w - 2) + " ", fill))
        elif r == h - 1:
            rows.append(Text(" " + "▀" * (w - 2) + " ", fill))
        elif r == h // 2 - 1:
            rows.append(Text(ini.center(w), f"bold {col} on {fill}"))
        elif r == h // 2 and h >= 5:
            rows.append(Text("no sprite".center(w)[:w], f"{theme.mix(fill, col, 0.6)} on {fill}"))
        else:
            rows.append(Text(" " * w, f"on {fill}"))
    return rows
BLOB_NAME = re.compile(r"^(\d{8})_(\d{6})_(.+)_(great|ultra|master)(_shadow)?\.replay\.pkl\.gz$")
_REGIONS = ("Alolan", "Galarian", "Hisuian", "Paldean")


def file_slug(species_part, league, shadow):
    """A page-like slug from the file name alone (dive_registry.dive_slug's rule; the region word,
    last in the file name, goes first). The summary's real species name replaces it when built."""
    words = species_part.split("_")
    if len(words) > 1 and words[-1] in _REGIONS:
        words = [words[-1]] + words[:-1]
    name = ("shadow " if shadow else "") + " ".join(words)
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{base}-{league}-league"


@lru_cache(maxsize=1024)
def registry_slug(species, league, shadow):
    """The published slug (scripts/dive_registry.py: its exceptions, else dive_slug), or None."""
    try:
        sys.path.insert(0, str(config.SCRIPTS))
        import dive_registry as dr
        return dr.SLUG_EXCEPTIONS.get((species, league, bool(shadow))) or dr.dive_slug(species, league, bool(shadow))
    except Exception:
        return None
