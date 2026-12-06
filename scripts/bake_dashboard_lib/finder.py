"""The "/" search: what it matches and which LEDs it lights."""


def search_text(slug):
    """What "/" searches in: the slug without '-league', dashes as spaces ('shadow annihilape great')."""
    return slug.removesuffix("-league").replace("-", " ")


def search_match(q, slug):
    """The search rule: case-insensitive; the query's words must each appear, in order and not
    overlapping, as substrings of search_text(slug). So 'ape', 'shadow ape' and 's ape' all find
    shadow-annihilape ('s' in 'shadow', then 'ape' after it); an empty query matches nothing."""
    toks = q.lower().split()
    if not toks:
        return False
    text, pos = search_text(slug), 0
    for t in toks:
        i = text.find(t, pos)
        if i < 0:
            return False
        pos = i + len(t)
    return True


def search_hits(s, q):
    """The dives a query matches, in bake order."""
    return [d.slug for d in s["dives"] if q and search_match(q, d.slug)]


def lit_ids(s, ui):
    """The LEDs (and ribbon names) lit up: the search's matches (the open prompt's, else the last
    accepted query's) and a clicked histogram bar's dives."""
    q = ui.search if ui.search is not None else ui.query
    out = set(search_hits(s, q)) if q else set()
    if ui.hbin:
        out |= set(ui.hbin[3])
    return frozenset(out)
