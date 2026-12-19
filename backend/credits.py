"""Conservative title/artist credit comparisons shared by recognition and catalogue."""
import re
import unicodedata


def fold(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return "".join(c for c in value if c.isalnum() and not unicodedata.combining(c))


FEATURE = r"(?:feat(?:uring)?\.?|ft\.?)"
SEPARATOR = re.compile(r"\s*(?:[,;×]|\s[&+/x]\s|\b(?:feat(?:uring)?\.?|ft\.?|with|and)\s+)\s*", re.I)


def artist_parts(value):
    return [s.strip() for s in SEPARATOR.split(str(value or "").strip()) if fold(s)][:12]


def split_title(value):
    """Strip only an explicit featured-artist credit; retain edition/version tags."""
    title = str(value or "").strip()
    featured = []
    pattern = re.compile(r"\s*[\[(]\s*" + FEATURE + r"\s+([^\])]+)[\])]", re.I)
    def capture(m):
        if re.search(r"\b(remix|edit|live|version|instrumental|acoustic|remaster(?:ed)?)\b", m.group(1), re.I):
            return m.group(0)
        featured.extend(artist_parts(m.group(1)))
        return ""
    title = pattern.sub(capture, title)
    m = re.search(r"\s+(?:[-–—]\s*)?" + FEATURE + r"\s+(.+)$", title, re.I)
    if m and not re.search(r"\b(remix|edit|live|version|instrumental|acoustic|remaster(?:ed)?)\b", m.group(1), re.I):
        featured.extend(artist_parts(m.group(1)))
        title = title[:m.start()]
    return title.strip(), featured


def same_title(a, b):
    return bool(fold(split_title(a)[0])) and fold(split_title(a)[0]) == fold(split_title(b)[0])


def equivalent_artists(a, b):
    """Equal credits with different join punctuation/order, not partial matches."""
    if fold(a) == fold(b):
        return True
    aa, bb = [fold(x) for x in artist_parts(a)], [fold(x) for x in artist_parts(b)]
    return len(aa) > 1 and sorted(aa) == sorted(bb)


def groups_for_record(record):
    groups, credited = [], []
    for c in record.get("artist-credit") or []:
        if not isinstance(c, dict):
            continue
        artist = c.get("artist") or {}
        name = c.get("name") or artist.get("name") or ""
        if name:
            groups.append({fold(x) for x in (name, artist.get("name")) if fold(x)})
            credited.append(name)
    return groups, credited


def credit_score(requested, requested_title, candidate_title, groups, names, complete=""):
    """Match all artist evidence, using actual credited groups (never fragments).
    A single known artist may identify a collaboration; prioritize lead/full credits.
    """
    if not requested or not same_title(requested_title, candidate_title):
        return 0
    guests = split_title(requested_title)[1]
    # Explicit featured credits in a catalogue title can complement artist metadata.
    groups = list(groups)
    for guest in split_title(candidate_title)[1]:
        k = fold(guest)
        if k and not any(k in g for g in groups):
            groups.append({k})
    if not groups:
        return 0
    key = fold(requested)
    parts = [fold(x) for x in artist_parts(requested)]
    all_names = set().union(*groups)
    # First respect actual group names, including AC/DC or Earth, Wind & Fire.
    full = key in {fold(complete), fold(" ".join(names))}
    exact = [i for i, g in enumerate(groups) if key in g]
    if full:
        score = 5
    elif exact:
        score = 4 if exact[0] == 0 else 2
    elif len(parts) > 1 and all(p in all_names for p in parts):
        score = 5 if all(any(p in g for p in parts) for g in groups) else 3
    else:
        return 0
    if any(fold(g) not in all_names for g in guests):
        return 0
    return score


def record_score(record, title, artist):
    groups, names = groups_for_record(record)
    complete = "".join(str(c.get("name") or (c.get("artist") or {}).get("name") or "") + str(c.get("joinphrase") or "") for c in record.get("artist-credit") or [] if isinstance(c, dict))
    return credit_score(artist, title, record.get("title"), groups, names, complete)


def plain_score(title, artist, other_title, other_artist, confirmed=None):
    """Unstructured catalogue credits: exact/full comparison first.
    Partial comma/ampersand credits need structured corroboration, lest a band
    name be incorrectly split into separate artists.
    """
    if not same_title(title, other_title) or not other_artist or not artist:
        return 0
    names = [other_artist]
    if re.search(r"\b" + FEATURE + r"\s+", other_artist, re.I):
        names = artist_parts(other_artist)
    elif confirmed and record_score(confirmed, title, artist) and record_score(confirmed, other_title, other_artist):
        names = artist_parts(other_artist)
        # Exact group names from the verified recording take precedence over split punctuation.
        groups, actual = groups_for_record(confirmed)
        if any(fold(other_artist) in g for g in groups):
            names = [other_artist]
    groups = [{fold(x)} for x in names]
    direct = credit_score(artist, title, other_title, groups, names, other_artist)
    if direct:
        return direct
    # Compare complete equivalent credits, but never accept a mere fragment.
    if equivalent_artists(artist, other_artist) and not split_title(title)[1]:
        return 5
    return 0
