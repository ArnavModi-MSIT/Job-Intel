"""
Best-effort city/country parsing from free-text location strings. Location
formats vary across ATS platforms (Greenhouse: "City, State", Oracle:
"City, State, Country", Workday/Phenom: sometimes a raw building/floor
string like "1401-G-India: 2-3 FL, 22A, STPI, Gurgaon") so this is
heuristic, not authoritative — good enough for filtering, not for anything
that needs to be reliably correct.
"""

import re
import unicodedata
from functools import lru_cache

# Not exhaustive — covers countries this project's current company list
# actually posts jobs in. Add more as needed; unmatched locations fall
# back to "Unknown" rather than a wrong guess. "ind" added alongside
# "india" — fetchers/amazon.py's own location field literally uses the
# 3-letter ISO code (country="IND"), which was previously unrecognized
# here and fell through to "Unknown" despite being an unambiguous India
# signal.
COUNTRIES = [
    "india", "ind", "united states", "usa", "us", "united kingdom", "uk",
    "canada", "australia", "singapore", "germany", "ireland",
    "netherlands", "france", "uae", "united arab emirates", "poland",
    "philippines", "mexico", "brazil", "japan", "china", "spain",
    "south korea", "serbia", "sweden", "italy", "switzerland",
    "denmark", "costa rica", "new zealand", "saudi arabia",
    "israel", "finland", "portugal", "austria",
    # Explicit country labels observed in the BCG/Phenom feed. Without
    # these, known foreign postings were treated as Unknown and retained.
    "morocco", "egypt", "indonesia", "kenya", "azerbaijan", "hungary",
    "south africa", "colombia", "chile", "belgium", "malaysia", "czechia",
    "czech republic", "thailand", "norway", "vietnam", "peru", "greece",
    "türkiye", "turkiye", "turkey", "republic of korea",
    "romania", "hong kong", "taiwan",
    # Seen in Workday/Phenom feeds with no other country signal ("Argentina -
    # Buenos Aires, Argentina", "Seoul, Korea, Republic of"); "Unknown" would
    # have kept these as possible India postings.
    "argentina", "korea", "uruguay", "ukraine", "russia", "nigeria", "pakistan",
    "bangladesh", "sri lanka", "nepal", "qatar", "kuwait", "bahrain", "luxembourg",
    "slovakia", "bulgaria", "lithuania", "latvia", "estonia", "croatia", "slovenia",
    "ecuador", "venezuela", "panama", "puerto rico", "dominican republic", "ghana",
    "ethiopia", "tanzania", "uganda", "jamaica",
    # Seen in the 24 December 2026 run, where "Unknown" had let them through.
    "armenia", "kazakhstan", "uzbekistan", "kyrgyzstan", "zambia", "zimbabwe", "bermuda",
    "cayman islands", "cyprus", "tunisia", "algeria", "jordan", "palestine", "lebanon", "oman", "iraq",
    "myanmar", "cambodia", "laos", "mongolia", "viet nam", "bolivia", "paraguay", "nicaragua",
    "honduras", "guatemala", "el salvador", "moldova", "albania", "montenegro", "north macedonia",
    "bosnia and herzegovina", "iceland", "malta", "belarus", "côte d'ivoire", "senegal", "cameroon",
    "rwanda", "botswana", "namibia", "mozambique", "angola", "mauritius", "maldives",
]

_COUNTRY_DISPLAY = {
    "usa": "United States", "us": "United States",
    "uk": "United Kingdom", "viet nam": "Vietnam",
    "uae": "United Arab Emirates",
    "ind": "India",
    "türkiye": "Türkiye", "turkiye": "Türkiye", "turkey": "Türkiye",
    "republic of korea": "South Korea", "korea": "South Korea", "czech republic": "Czechia",
}

# US state abbreviations — needed because many US postings (particularly
# Greenhouse/Ashby boards, e.g. Anthropic/OpenAI added this session) write
# locations as "City, ST" with just a state abbreviation, never spelling
# out "United States"/"USA" anywhere in the string ("San Francisco, CA",
# "New York City, NY; San Francisco, CA; Seattle, WA"). Without this,
# parse_country() fell through to "Unknown" for every such posting — and
# since is_india_or_unknown() deliberately treats "Unknown" as pass-
# through (so a genuinely unparseable India posting is never wrongly
# discarded), that silently let a large volume of clearly-US-only
# postings straight through the save-time filter and into the UI.
_US_STATE_ABBREVIATIONS = {
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id",
    "il", "in", "ia", "ks", "ky", "la", "me", "md", "ma", "mi", "mn", "ms",
    "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok",
    "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv",
    "wi", "wy", "dc",
}

# Some ATS boards publish the full state name, or just a well-known US city.
# These are unambiguous location signals observed in saved Databricks/OpenAI
# postings; unknown locations still pass through for manual review.
_US_STATE_NAMES = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
    "maine", "maryland", "massachusetts", "michigan", "minnesota",
    "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon",
    "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington",
    "west virginia", "wisconsin", "wyoming",
}
_US_CITY_ONLY = {"san francisco", "seattle", "mountain view", "bellevue", "chicago", "boston"}
_US_STATE_RE = re.compile(r"\b(?:" + "|".join(re.escape(name) for name in sorted(_US_STATE_NAMES, key=len, reverse=True)) + r")\b")

# Tokens that show up as a location segment but aren't a real city —
# work-arrangement descriptors. Excluded from being picked as the "city"
# candidate (see parse_city), but kept as a legitimate LAST-RESORT
# fallback when no real city is present at all — "Remote" genuinely is
# the honest answer for a location string that's just "Remote, India".
_NON_CITY_TERMS = {
    "remote", "work from home", "wfh", "hybrid", "onsite",
    "various locations", "multiple locations",
}
# Country names are excluded from city candidacy too (see parse_city) —
# without this, "Remote, India" would skip "Remote" only to wrongly
# return "India" (a country) as if it were a city.
_NON_CITY_TOKENS = _NON_CITY_TERMS | set(COUNTRIES)


_FOREIGN_CITY_COUNTRY = {
    "london": "United Kingdom", "manchester": "United Kingdom", "edinburgh": "United Kingdom",
    "tokyo": "Japan", "osaka": "Japan", "seoul": "South Korea", "suwon": "South Korea",
    "beijing": "China", "shanghai": "China", "shenzhen": "China", "hong kong": "Hong Kong",
    "taipei": "Taiwan", "singapore": "Singapore", "dubai": "United Arab Emirates",
    "abu dhabi": "United Arab Emirates", "sydney": "Australia", "melbourne": "Australia",
    "toronto": "Canada", "vancouver": "Canada", "paris": "France", "berlin": "Germany",
    "munich": "Germany", "frankfurt": "Germany", "amsterdam": "Netherlands", "dublin": "Ireland",
    "zurich": "Switzerland", "warsaw": "Poland", "krakow": "Poland", "madrid": "Spain",
    "milan": "Italy", "stockholm": "Sweden", "tel aviv": "Israel", "kuala lumpur": "Malaysia",
    "bangkok": "Thailand", "jakarta": "Indonesia", "manila": "Philippines", "ho chi minh city": "Vietnam",
    "sao paulo": "Brazil", "mexico city": "Mexico", "new york": "United States", "austin": "United States",
    "san jose": "United States", "los angeles": "United States", "atlanta": "United States",
    "dallas": "United States", "houston": "United States", "denver": "United States",
    "san francisco": "United States", "sf": "United States", "nyc": "United States", "seattle": "United States",
    "chicago": "United States", "boston": "United States", "palo alto": "United States", "miami": "United States",
    "mountain view": "United States", "bellevue": "United States", "district of columbia": "United States",
    "são paulo": "Brazil", "zürich": "Switzerland", "barcelona": "Spain", "lisbon": "Portugal",
    "bucharest": "Romania", "ontario": "Canada", "riyadh": "Saudi Arabia",
}
# Longest first, whole words: "Hybrid - London", "Dublin/London", "Sydney Or Melbourne".
_FOREIGN_CITY_RE = re.compile(
    r"\b(" + "|".join(re.escape(c) for c in sorted(_FOREIGN_CITY_COUNTRY, key=len, reverse=True)) + r")\b")
# "GB-London", "AU-Sydney", "FutureSite-DE-Berlin" (Snowflake). Upper case only.
_COUNTRY_PREFIXES = {
    "GB": "United Kingdom", "UK": "United Kingdom", "US": "United States", "AU": "Australia", "JP": "Japan",
    "KR": "South Korea", "DE": "Germany", "NL": "Netherlands", "PL": "Poland", "CA": "Canada", "FR": "France",
    "SE": "Sweden", "CH": "Switzerland", "IL": "Israel", "SG": "Singapore", "AE": "United Arab Emirates",
    "IE": "Ireland", "ES": "Spain", "IT": "Italy", "BR": "Brazil", "MX": "Mexico", "HK": "Hong Kong",
}
_COUNTRY_PREFIX_RE = re.compile(r"^(?:FutureSite-)?([A-Z]{2})-[A-Z]")
# ISO codes standing alone as a comma segment: "Zagreb, HRV", "Central, HK".
_COUNTRY_CODES = {
    "GBR": "United Kingdom", "USA": "United States", "AUS": "Australia", "CAN": "Canada", "FRA": "France",
    "DEU": "Germany", "HRV": "Croatia", "CRI": "Costa Rica", "MYS": "Malaysia", "SGP": "Singapore",
    "HK": "Hong Kong", "HKG": "Hong Kong", "KSA": "Saudi Arabia", "SAU": "Saudi Arabia", "ARE": "United Arab Emirates",
    "POL": "Poland", "IRL": "Ireland", "NLD": "Netherlands", "ESP": "Spain", "ITA": "Italy", "JPN": "Japan",
    "KOR": "South Korea", "CHN": "China", "PHL": "Philippines", "MEX": "Mexico", "BRA": "Brazil",
}


@lru_cache(maxsize=65536)
def parse_country(location):
    if not location:
        return "Unknown"
    text = location.lower()
    for c in COUNTRIES:
        if re.search(rf"\b{re.escape(c)}\b", text):
            return _COUNTRY_DISPLAY.get(c, c.title())
    # Fallback: no country name spelled out anywhere, but a US state
    # abbreviation appears as its own segment. Split on "," AND ";" AND
    # "|" — some postings join multiple full locations with semicolons or
    # pipes rather than commas alone (e.g. the "New York City, NY; San
    # Francisco, CA; Seattle, WA" case above). Exact segment match only,
    # not a substring search — avoids a state abbreviation coincidentally
    # appearing inside an unrelated word.
    segments = [s.strip() for s in re.split(r"[,;|]", text)]
    if any(seg in _US_STATE_ABBREVIATIONS for seg in segments):
        return "United States"
    if _US_STATE_RE.search(text) or text.strip() in _US_CITY_ONLY or re.search(r"\bwashington\s*,?\s*d\.?c\.?\b", text):
        return "United States"
    # ISO 3166-1 alpha-2 country-code prefix, e.g. "IN-Pune", "GB-London",
    # "DE-Munich" — confirmed as Snowflake's own Ashby location convention
    # (not a platform-wide Ashby standard: checked the other three Ashby
    # companies already in this file, none use it). Anchored to the very
    # START of the string only, mirroring the US-state-abbreviation check's
    # own "exact segment, not substring" discipline — this is deliberately
    # NOT a general "in" substring match, which would be a real hazard
    # ("in" is one of the most common words in English). Checked for a
    # possible India/Indiana collision (the same class of bug already hit
    # once for SuccessFactors elsewhere in this project): every US posting
    # observed in this dataset uses a different format entirely ("Austin,
    # TX", "US, Remote" — full state suffix or literal "US", never a
    # hyphenated 2-letter PREFIX), so "IN-" specifically was never observed
    # to mean Indiana here.
    if re.match(r"^in-", text):
        return "India"
    # An Indian city beside foreign ones ("Dubai, Bangalore") may still be an
    # India posting, so the foreign signals below apply only without one.
    if _INDIA_CITY_RE.search(text):
        return "Unknown"
    prefix = _COUNTRY_PREFIX_RE.match(location.strip())
    if prefix and prefix.group(1) in _COUNTRY_PREFIXES:
        return _COUNTRY_PREFIXES[prefix.group(1)]
    for segment in re.split(r"[,;|]", location):
        if segment.strip() in _COUNTRY_CODES:
            return _COUNTRY_CODES[segment.strip()]
    # A well-known foreign city with no country spelled out ("London", "Tokyo").
    city = _FOREIGN_CITY_RE.search(text)
    return _FOREIGN_CITY_COUNTRY[city.group(1)] if city else "Unknown"


def parse_city(location):
    """Best-effort: take the first comma-or-slash-separated segment that
    looks like a real city name — not a building/floor code, not a
    work-arrangement descriptor (Remote/Hybrid/etc.), not a country name.
    Some Workday locations start with digits ("1401-G-India") — skip
    segments that start with a digit or have fewer than 3 letters.

    Splits on "/" as well as "," — some ATS platforms combine multiple
    location descriptors that way (e.g. "Bengaluru / Remote, India"),
    and without splitting on "/" too, that whole compound string would
    get returned as one awkward value ("Bengaluru / Remote") instead of
    correctly identifying "Bengaluru" as the actual city.

    Falls back to the first non-city term found (e.g. "Remote") if no
    segment looks like a real city at all — that's the honest answer for
    a string like "Remote, India", rather than an empty result or an
    arbitrary pick."""
    if not location:
        return ""
    raw_parts = re.split(r"[,/]", location)
    parts = [p.strip() for p in raw_parts if p.strip()]
    fallback = None
    for p in parts:
        if p.lower() in _NON_CITY_TOKENS:
            if fallback is None:
                fallback = p
            continue
        letters = sum(c.isalpha() for c in p)
        if letters >= 3 and not re.match(r"^\d", p):
            return p
    return fallback or (parts[0] if parts else location)


def is_india_or_unknown(location):
    """True if the job's country is India, or couldn't be determined at all.
    Used to gate expensive per-job detail-fetches (e.g. fetching a full
    description via a second API call) — skip that extra work for postings
    confidently outside India (this project is India-focused), but never
    skip, and never drop the job itself, just because the country couldn't
    be parsed. Reused by any fetcher that adds a detail-fetch step, not just
    SmartRecruiters."""
    return parse_country(location) in ("India", "Unknown")


def is_workday_location_placeholder(location):
    """A listing's aggregate count is not a location or country signal."""
    return bool(re.fullmatch(r"\s*(?:\d+|multiple|various)\s+locations?\s*", location or "", re.I))


_REMOTE_RE = re.compile(r"\bremote\b|\bwork\s*from\s*home\b|\bwfh\b", re.I)


def is_remote(location):
    """True if the LOCATION string itself signals a remote/WFH posting.

    Deliberately checked as one substring search across the whole raw
    string, not routed through parse_city()'s segment-by-segment city-vs-
    non-city logic — that logic only ever looks at one comma/slash-split
    segment at a time and returns as soon as it finds a real city, which
    silently loses the remote signal for a common real shape like
    "Bengaluru / Remote, India" (parse_city correctly returns "Bengaluru"
    there — the right answer for the city column — but that means city-
    parsing alone can't also answer "is this remote" for a mixed string
    like that). Checking the raw string directly still catches it, and
    also catches dash-joined shapes like "Remote - India" that parse_city's
    comma/slash splitter never even segments.

    Deliberately does NOT look at the job description. Descriptions
    routinely mention "remote" for reasons unrelated to this posting's own
    work arrangement (a benefits blurb about "occasional remote days", an
    unrelated "remote troubleshooting" skill, or even "this role is NOT
    remote") — a bare substring search over description text produces
    exactly the kind of noisy, unreliable match this function exists to
    avoid. The location field is what ATS platforms themselves use to tag
    a posting remote — the one place this is an intentional signal rather
    than incidental wording.

    Deliberately does NOT count "hybrid"/"onsite" as remote — those still
    require some in-person presence, which isn't what filtering for
    "remote" is asking for."""
    if not location:
        return False
    return bool(_REMOTE_RE.search(location))


def is_smartrecruiters_india_location(location):
    """Legacy SR rows end in an API country code or normalized India label.

    This check is source-specific: IN elsewhere may denote Indiana. Unknown
    locations are not evidence of India when this API provides country codes.
    """
    if not isinstance(location, str): return False
    return bool(re.search(r"(?:^|,)\s*(?:India|in)\s*(?:\(Remote\))?\s*$",location,re.I))


# Indian cities this project's sources post in, mapped to their state, so a
# bare city ("Jaipur") or a street address that merely contains one can be
# written as the "City, State, India" form every other source uses.
_CITY_SPELLINGS = {
    "bangalore": "Bengaluru", "bengalooru": "Bengaluru", "bangaluru": "Bengaluru", "bengalore": "Bengaluru",
    "bengaluru urban": "Bengaluru", "bangalore urban": "Bengaluru", "blr": "Bengaluru",
    "gurgaon": "Gurugram", "bombay": "Mumbai", "madras": "Chennai", "calcutta": "Kolkata",
    "poona": "Pune", "mysore": "Mysuru", "trivandrum": "Thiruvananthapuram", "cochin": "Kochi",
    "baroda": "Vadodara", "vizag": "Visakhapatnam", "new delhi": "New Delhi",
}
# Segments that only restate the state or country of an Indian city.
_INDIA_FILLER = {"india", "in", "ind", "ka", "karnataka", "hr", "haryana", "mh", "maharashtra", "tn", "tamil nadu",
                 "ts", "tg", "telangana", "up", "uttar pradesh", "dl", "delhi", "wb", "west bengal", "gj", "gujarat",
                 "rj", "rajasthan", "kl", "kerala", "ap", "andhra pradesh", "mp", "madhya pradesh", "pb", "punjab",
                 "or", "od", "odisha", "ch", "chandigarh", "urban", "rural", "ncr", "karnataka state"}
_INDIA_CITY_STATES = {
    "jaipur": ("Jaipur", "Rajasthan"), "bengaluru": ("Bengaluru", "Karnataka"),
    "bangalore": ("Bengaluru", "Karnataka"), "hyderabad": ("Hyderabad", "Telangana"),
    "pune": ("Pune", "Maharashtra"), "mumbai": ("Mumbai", "Maharashtra"),
    "navi mumbai": ("Navi Mumbai", "Maharashtra"), "thane": ("Thane", "Maharashtra"),
    "chennai": ("Chennai", "Tamil Nadu"), "coimbatore": ("Coimbatore", "Tamil Nadu"),
    "kolkata": ("Kolkata", "West Bengal"), "gurugram": ("Gurugram", "Haryana"),
    "gurgaon": ("Gurugram", "Haryana"), "faridabad": ("Faridabad", "Haryana"),
    "noida": ("Noida", "Uttar Pradesh"), "greater noida": ("Greater Noida", "Uttar Pradesh"),
    "ghaziabad": ("Ghaziabad", "Uttar Pradesh"), "lucknow": ("Lucknow", "Uttar Pradesh"),
    "new delhi": ("New Delhi", "Delhi"), "delhi": ("Delhi", "Delhi"),
    "ahmedabad": ("Ahmedabad", "Gujarat"), "gandhinagar": ("Gandhinagar", "Gujarat"),
    "chandigarh": ("Chandigarh", "Chandigarh"), "mohali": ("Mohali", "Punjab"),
    "indore": ("Indore", "Madhya Pradesh"), "bhopal": ("Bhopal", "Madhya Pradesh"),
    "nagpur": ("Nagpur", "Maharashtra"), "kochi": ("Kochi", "Kerala"),
    "thiruvananthapuram": ("Thiruvananthapuram", "Kerala"), "mysuru": ("Mysuru", "Karnataka"),
    "mysore": ("Mysuru", "Karnataka"), "visakhapatnam": ("Visakhapatnam", "Andhra Pradesh"),
    "bhubaneswar": ("Bhubaneswar", "Odisha"), "vadodara": ("Vadodara", "Gujarat"),
    "surat": ("Surat", "Gujarat"),
}
# Every known spelling -> (city, state). Longest first, so "New Delhi" and
# "Navi Mumbai" win over the shorter name inside them.
_INDIA_CITY_ALIASES = {**{alias: _INDIA_CITY_STATES[city.lower()] for alias, city in _CITY_SPELLINGS.items()
                          if city.lower() in _INDIA_CITY_STATES}, **_INDIA_CITY_STATES}
_INDIA_CITY_RE = re.compile(
    r"\b(" + "|".join(re.escape(a) for a in sorted(_INDIA_CITY_ALIASES, key=len, reverse=True)) + r")\b", re.I)
_LIST_JOINERS = {"and", "or"}
_STREET_WORDS_RE = re.compile(
    r"\d|\b(?:road|rd|street|st\.|floor|fl\b|tower|park|block|sector|plot|building|bldg|campus|"
    r"tech\s*park|highway|nagar|layout|phase|survey|no\.)\b", re.I)


def _india_cities(text):
    """"City, State, India" for an Indian location in an unusual arrangement, else ""."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    if parse_country(plain) not in ("India", "Unknown") or is_remote(plain):
        return ""  # is_remote() reads this string later, so a remote label must survive
    lowered = plain.lower()
    if _FOREIGN_CITY_RE.search(lowered):
        return ""
    cities = list(dict.fromkeys(_INDIA_CITY_ALIASES[m.group(1).lower()] for m in _INDIA_CITY_RE.finditer(lowered)))
    if ("New Delhi", "Delhi") in cities:
        cities = [c for c in cities if c != ("Delhi", "Delhi")]
    if len(cities) == 1:
        # Without the country spelled out, a longer phrase is not proof enough.
        if parse_country(plain) != "India" and len(re.findall(r"[a-z]+", lowered)) > 4:
            return ""
        hybrid = " (Hybrid)" if re.search(r"\bhybrid\b", lowered) else ""
        return f"{cities[0][0]}, {cities[0][1]}, India{hybrid}"
    if len(cities) > 1:
        rest = re.findall(r"[a-z]+", _INDIA_CITY_RE.sub(" ", lowered))
        if all(word in _INDIA_FILLER or word in _LIST_JOINERS for word in rest):
            return "; ".join(f"{city}, {state}, India" for city, state in cities)
    return ""


@lru_cache(maxsize=65536)
def clean_location(location):
    """Normalize a stored location string.

    - a bare Indian city ("Jaipur") gains its state and country;
    - a street/building address that names a known Indian city ("Samsung R&D
      Campus, 1st Floor, Tower B, Bagmane Tech Park, Bengaluru") becomes
      "City, State, India".
    - an India location naming one known city in any arrangement ("IN - Bengaluru",
      "India, Bangalore, RMZ", "Bengaluru, Karnātaka") becomes the same form, and one
      that only lists several becomes a ";" list.
    Anything else is returned with whitespace tidied, never guessed at."""
    text = re.sub(r"\s+", " ", (location or "").replace("\xa0", " ")).strip(" ,;")
    if not text:
        return ""
    if ";" in text:
        return "; ".join(dict.fromkeys(part for part in (clean_location(p) for p in text.split(";")) if part))
    # "Chennai, Tamil Nadu, India, Bengaluru, Karnataka, India"
    pieces = [p for p in re.split(r"(?<=\bIndia),\s*", text) if p.strip().lower() != "india"]
    if len(pieces) > 1 and all(_INDIA_CITY_RE.search(p) and p.endswith("India") for p in pieces):
        return "; ".join(dict.fromkeys(clean_location(p) for p in pieces))
    named = _india_cities(text)
    if named:
        return named
    # One canonical spelling per city: "Bangalore", "Bengaluru, KA", "BLR, IN" ... -> Bengaluru.
    segments = [seg.strip() for seg in re.split(r"[,]", text) if seg.strip()]
    head = _CITY_SPELLINGS.get(segments[0].lower(), segments[0]) if segments else ""
    if head.lower() in _INDIA_CITY_STATES or head.lower() in {v[0].lower() for v in _INDIA_CITY_STATES.values()}:
        rest = [seg.lower().rstrip(". ") for seg in segments[1:]]
        if all(seg in _INDIA_FILLER or re.fullmatch(r"\d{5,6}", seg) or seg == head.lower() for seg in rest):
            city, state = _INDIA_CITY_STATES.get(head.lower()) or next(
                v for v in _INDIA_CITY_STATES.values() if v[0].lower() == head.lower())
            return f"{city}, {state}, India"
    lowered = text.lower()
    for alias in sorted(_INDIA_CITY_STATES, key=len, reverse=True):
        if not re.search(rf"\b{re.escape(alias)}\b", lowered):
            continue
        city, state = _INDIA_CITY_STATES[alias]
        if lowered == alias or lowered in (alias + ", india", alias + " india"):
            return f"{city}, {state}, India"
        if parse_country(text) in ("India", "Unknown") and _STREET_WORDS_RE.search(text) and ";" not in text:
            return f"{city}, {state}, India"
        break
    return text
