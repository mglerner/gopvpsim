"""A dive's page on the local site: its slug, its path, whether it exists."""
import re
import stat
import sys
from pathlib import Path

from . import config, pokedata, summary, spgap


def rel_path(s, p):
    """p relative to the repo root when it is inside it (a footer message stays short enough to
    show its file name at 80 columns), else as it is."""
    try:
        return str(Path(p).relative_to(Path(s["root"]).resolve()))
    except ValueError:
        return str(p)


def _article_slug(species):
    try:
        sys.path.insert(0, str(config.SCRIPTS))
        from ml_guide_slugs import article_slug
        return article_slug(species)
    except Exception:                                # the same formula (scripts/ml_guide_slugs.py)
        return species.lower().replace(" ", "-").replace("(", "").replace(")", "")


def page_path(s, sel):
    """(absolute index.html path, None) of the selected finished dive's local page, else (None,
    why). A dive: userdata/website/<slug>/index.html (browse: the slug from the summary's species by
    dive_registry.dive_slug when it is built, else from the file name); a Master guide:
    userdata/website/articles/<article_slug>-ml-iv-guide/index.html (scripts/ml_guide_slugs.py)."""
    root = Path(s["root"]).resolve()
    if sel and sel.startswith("ml:"):
        item = next((it for it in (s.get("ml") or {}).get("items", []) if it[0] == int(sel[3:])), None)
        if item is None:
            return None, "not finished yet"
        if not item[2]:
            return None, "this guide FAILED: no page"
        species = re.sub(r" \[floor \d+\]$", "", item[3]).strip()
        p = root / "userdata" / "website" / "articles" / f"{_article_slug(species)}-ml-iv-guide" / "index.html"
    else:
        d = next((x for x in s["dives"] if x.slug == sel), None)
        if d is None:
            return None, "no dive selected"
        if d.state != "done":
            return None, "not finished yet"
        p = root / "userdata" / "website" / page_slug(s, d) / "index.html"
    st = summary._fstat(p)                                   # (inside a --watch frame: this tick's stat, not the disk)
    return (p, None) if st is not None and stat.S_ISREG(st.st_mode) else (None, f"page not found: {rel_path(s, p)}")


def page_slug(s, d):
    """The website slug of a dive: its own in the bake view; in browse mode the summary's species
    through dive_registry when the summary is built, else the file-name rule."""
    if not s.get("browse"):
        return d.slug
    g = spgap.dive_gap(s, d)
    if g and g.get("species") and g.get("league"):
        return pokedata.registry_slug(g["species"], g["league"], bool(g.get("shadow"))) or d.slug
    return d.slug


def browse_flag(s, d):
    """'no page' (the site has no page for this blob's slug: retired, or a slug the file name does
    not give before the summary is built), 'old' (the blob predates the newest bake: an older
    engine's numbers, as on the page it published then), else None."""
    m = spgap._bmemo(s)
    if m is not None and d.slug in m["flag"]:
        return m["flag"][d.slug]
    f = None
    if page_path(s, d.slug)[0] is None:
        f = "no page"
    elif s.get("bake_start") and d.end and d.end < s["bake_start"]:
        f = "old"
    if m is not None:
        m["flag"][d.slug] = f
    return f
