"""Resolve a resume-based search area without inferring a home address."""
import re
from dataclasses import dataclass


NCR = ("delhi", "ncr", "noida", "gurugram", "gurgaon", "ghaziabad", "faridabad", "greater noida")
INDIA = ("india", *NCR, "bengaluru", "bangalore", "mumbai", "pune", "hyderabad",
         "chennai", "kolkata", "ahmedabad", "jaipur", "kochi", "cochin", "chandigarh",
         "indore", "surat", "lucknow", "nagpur", "bhubaneswar", "thiruvananthapuram",
         "trivandrum", "coimbatore", "mysuru", "mysore", "vadodara", "visakhapatnam",
         "vizag", "bijnor", "dehradun", "mohali", "gandhinagar", "pan india",
         "uttar pradesh", "uttarakhand", "maharashtra", "karnataka", "telangana",
         "tamil nadu", "kerala", "gujarat", "rajasthan", "west bengal", "haryana",
         "punjab", "madhya pradesh", "andhra pradesh", "odisha", "orissa", "bihar",
         "jharkhand", "chhattisgarh", "goa", "assam", "himachal pradesh",
         "jammu and kashmir", "ladakh", "manipur", "meghalaya", "mizoram", "nagaland",
         "sikkim", "tripura", "arunachal pradesh", "puducherry", "pondicherry",
         "andaman and nicobar", "lakshadweep", "dadra and nagar haveli", "daman and diu",
         "kanpur", "varanasi", "prayagraj", "meerut", "agra", "bareilly", "aligarh",
         "navi mumbai", "thane", "bhopal", "raipur", "patna", "ranchi")
COUNTRY_NAMES = {
    "India": ("india", "ind"),
    "United States": ("united states", "usa", "u.s.a."),
    "United Kingdom": ("united kingdom", "uk", "great britain", "england", "scotland", "wales", "northern ireland"),
    "Canada": ("canada",),
    "Australia": ("australia",),
    "United Arab Emirates": ("united arab emirates", "uae"),
    "Germany": ("germany", "deutschland"),
    "France": ("france",),
    "Singapore": ("singapore",),
    "Japan": ("japan",),
    "Ireland": ("ireland",),
    "Netherlands": ("netherlands",),
    "Pakistan": ("pakistan",),
    "Bangladesh": ("bangladesh",),
    "Nepal": ("nepal",),
    "Sri Lanka": ("sri lanka",),
}
REGIONAL_ALIASES = {
    "India": INDIA[1:],
    "United States": ("california", "new york", "texas", "washington dc", "san francisco", "seattle"),
    "United Kingdom": ("london", "edinburgh", "manchester"),
    "Canada": ("ontario", "british columbia", "toronto", "vancouver", "montréal", "montreal"),
    "Australia": ("new south wales", "queensland", "sydney", "melbourne"),
    "United Arab Emirates": ("dubai", "abu dhabi"),
}
GLOBAL = ("anywhere", "worldwide", "global")


@dataclass(frozen=True)
class SearchArea:
    locations: tuple[str, ...]
    source: str
    remote: bool
    remote_regions: tuple[str, ...] = ()

    def accepts(self, location: str, remote: bool) -> bool:
        explicit = _explicit_countries(location)
        allowed = {country for area in (*self.locations, *self.remote_regions) if (country := infer_country(area))}
        if explicit and allowed and explicit.isdisjoint(allowed):
            return False
        remote = remote or _mentions(location, "remote")
        if remote:
            if not self.remote:
                return False
            return any(_mentions(location, term) for term in (*GLOBAL, *(alias for area in (*self.remote_regions, *self.locations) for alias in _aliases(area))))
        return not self.locations or any(
            _mentions(location, alias)
            for area in self.locations
            for alias in _aliases(area)
        )


def _mentions(text: str, term: str) -> bool:
    pattern = r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)"
    return bool(term.strip() and re.search(pattern, text, re.I))


def _explicit_countries(text: str) -> set[str]:
    return {country for country, aliases in COUNTRY_NAMES.items() if any(_mentions(text, alias) for alias in aliases)}


def infer_country(location: str) -> str | None:
    explicit = _explicit_countries(location)
    if len(explicit) == 1:
        return next(iter(explicit))
    if explicit:
        return None
    inferred = {country for country, regions in REGIONAL_ALIASES.items()
                if any(_mentions(location, alias) for alias in regions)}
    return next(iter(inferred)) if len(inferred) == 1 else None


def _aliases(area: str) -> tuple[str, ...]:
    country = next((name for name in COUNTRY_NAMES if name.casefold() == area.casefold()), None)
    if country:
        return COUNTRY_NAMES[country] + REGIONAL_ALIASES.get(country, ())
    return NCR if _is_ncr_region(area) else (area,)


def _is_ncr_region(text: str) -> bool:
    return bool(re.fullmatch(r"(?:delhi[– -])?ncr", text.strip(), re.I))


def resolve_area(candidate, settings) -> SearchArea:
    preferred = tuple(location.strip() for location in settings.preferred_locations if location.strip())
    if preferred:
        regions = tuple(dict.fromkeys(country for place in preferred if (country := infer_country(place))))
        remote = settings.open_to_remote if settings.open_to_remote is not None else bool(regions)
        return SearchArea(preferred, "preferences", remote, regions)

    header = "\n".join(candidate.resume_text.splitlines()[:4])
    hints = (candidate.contact.location, header, *(entry.location for entry in candidate.education))
    country = next((country for hint in hints if (country := infer_country(hint))), None)
    if country:
        return SearchArea((country,), "resume", settings.open_to_remote is not False, (country,))
    return SearchArea((), "unset", settings.open_to_remote is True)
