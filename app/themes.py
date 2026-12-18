"""Rules that keep the plan on-audience (US, English, potential customers) and group topics into clear themes."""
from __future__ import annotations

import re

# --- searches from people looking for a job, not for the business's service
JOB_SEEKER = re.compile(
    r"\b(salary|salaries|wages?|pay well|jobs?|hiring|careers?|vacanc\w*|job openings?|resume|cv|"
    r"interview\w*|internships?|interns?|junior|entry level|part[- ]time|full[- ]time|how to become|become an?|"
    r"roles?|responsibilities|job description|skills required|day in the life|how much do .* (make|earn)|earnings|"
    r"in demand|degrees?|masters?|mba|phd|universit(y|ies)|colleges?|scholarships?|"
    r"glassdoor|indeed|linkedin jobs|upwork|fiverr|freelancer jobs|reddit|quora|work from home)\b")

# --- other languages (common words in SEO queries)
FOREIGN_WORDS = {
    # German
    "gehalt", "kosten", "werden", "partnerschaft", "erfahrung", "kaufen", "unternehmen", "preise", "agentur", "beratung", "berater", "verzeichnis", "stellenangebote", "für", "und",
    "wie", "deutsch", "deutschland", "erfahrungen", "anleitung", "vergleich",
    # Dutch
    "vacature", "vacatures", "salaris", "prijs", "prijzen", "voor", "het", "een", "nederland",
    "nederlands", "ervaringen", "worden", "implementatie", "inzetten", "kopen", "beste", "zakelijk",
    # French
    "salaire", "agence", "emploi", "avec", "qu'est", "quest", "francais", "français", "tarif",
    # Spanish / Portuguese / Italian
    "precio", "precios", "salario", "agencia", "empleo", "trabajo", "para", "que", "qué", "como", "cómo",
    "preço", "salário", "agência", "vagas", "prezzo", "stipendio", "agenzia", "lavoro", "gratuito", "español",
}

# --- places outside the US
NON_US_PLACES = re.compile(r"\b(" + "|".join([
    "uk", "united kingdom", "england", "scotland", "wales", "britain", "london", "manchester", "birmingham uk",
    "leeds", "glasgow", "edinburgh", "bristol", "liverpool", "ireland", "dublin", "australia", "aus", "sydney",
    "melbourne", "brisbane", "perth", "adelaide", "canberra", "gold coast", "new zealand", "nz", "auckland",
    "wellington", "canada", "toronto", "vancouver", "montreal", "calgary", "ottawa", "india", "bangalore",
    "bengaluru", "mumbai", "delhi", "hyderabad", "pune", "chennai", "pakistan", "dubai", "uae", "abu dhabi",
    "saudi", "qatar", "singapore", "malaysia", "philippines", "manila", "hong kong", "japan", "tokyo", "china",
    "germany", "berlin", "munich", "hamburg", "frankfurt", "netherlands", "holland", "amsterdam", "rotterdam",
    "utrecht", "eindhoven", "maastricht", "limburg", "den haag", "belgium", "brussels", "antwerp", "france",
    "paris", "lyon", "spain", "madrid", "barcelona", "italy", "milan", "rome", "portugal", "lisbon", "sweden",
    "stockholm", "norway", "oslo", "denmark", "copenhagen", "finland", "helsinki", "switzerland", "zurich",
    "austria", "vienna", "poland", "warsaw", "south africa", "cape town", "johannesburg", "nigeria", "lagos",
    "kenya", "nairobi", "brazil", "sao paulo", "mexico", "mexico city", "argentina", "colombia", "chile",
    "emea", "apac", "latam", "europe", "european", "asia", "dach", "benelux", "nordics",
]) + r")\b")

# --- US places (for location landing pages)
US_STATES = ["alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware",
             "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky",
             "louisiana", "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri",
             "montana", "nebraska", "nevada", "new hampshire", "new jersey", "new mexico", "new york",
             "north carolina", "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
             "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont", "virginia", "washington",
             "west virginia", "wisconsin", "wyoming"]
US_CITIES = ["nyc", "los angeles", "chicago", "houston", "phoenix", "philadelphia", "san antonio",
             "san diego", "dallas", "austin", "jacksonville", "fort worth", "columbus", "charlotte",
             "san francisco", "sf", "bay area", "silicon valley", "indianapolis", "seattle", "denver", "boston",
             "nashville", "detroit", "portland", "las vegas", "memphis", "louisville", "baltimore", "milwaukee",
             "albuquerque", "tucson", "fresno", "sacramento", "kansas city", "atlanta", "miami", "orlando",
             "tampa", "raleigh", "omaha", "minneapolis", "st louis", "saint louis", "pittsburgh", "cincinnati",
             "cleveland", "salt lake city", "richmond", "new orleans", "honolulu", "boise", "des moines",
             "grand rapids", "ann arbor", "dc", "washington dc", "brooklyn", "manhattan", "long island",
             "orange county", "san jose", "irvine", "scottsdale", "plano", "boulder", "buffalo", "rochester",
             "hartford", "providence", "charleston", "savannah", "birmingham", "oklahoma city", "tulsa",
             "spokane", "tacoma", "madison", "st paul", "fort lauderdale", "west palm beach", "naples",
             "sarasota", "durham", "greenville", "knoxville", "chattanooga", "little rock", "anchorage",
             "usa", "united states"]
US_PLACES = re.compile(r"\b(" + "|".join(sorted(US_STATES + US_CITIES, key=len, reverse=True)) + r")\b")
NEAR_ME = re.compile(r"\b(near me|nearby|in my area|close to me)\b")

# --- topic themes, checked in order (first match wins)
THEMES = [
    ("Pricing & Cost", re.compile(r"\b(price|prices|pricing|cost|costs|rates?|fees?|cheap|affordable|budget|"
                                  r"hourly|quote|how much|worth it|roi|packages?)\b")),
    ("Comparisons & Alternatives", re.compile(r"\b(vs|versus|alternatives?|compare|compared|comparison|"
                                              r"competitors?|reviews?|best|top|rated|ranking|or not)\b")),
    ("Services & Providers", re.compile(r"\b(firms?|compan(y|ies)|agenc(y|ies)|experts?|freelance\w*|services?|"
                                        r"specialists?|hire|hiring a|outsourc\w*|consulting partners?|fractional|"
                                        r"certified|remote|revops|implementation partner)\b")),
    ("Learning & Certification", re.compile(r"\b(certification|certified|certificate|course|courses|training|"
                                            r"learn|learning|academy|exam|tutorials?|bootcamp|class(es)?)\b")),
    ("How-To & Setup", re.compile(r"\b(how to|how do|setup|set up|implementation|implement|migrat\w*|"
                                  r"onboarding|integrat\w*|configure|install\w*|steps|checklist|template|examples?)\b")),
    ("Basics & FAQs", re.compile(r"^(what|why|when|who|is|are|does|do|can|should)\b|\b(meaning|definition|"
                                 r"benefits|pros and cons|explained|do i need|vs in-house)\b")),
]


# --- existing users doing account tasks, and event/news lookups: not content opportunities
ACCOUNT_NAV = re.compile(r"\b(login|log in|sign in|signin|portal|dashboard|invite links?|invites?|seats|badges?|"
                         r"logos? (png|svg|vector|download|files?)|partner logos?|"
                         r"png|svg|commissions?|deal registration|status page|customer service|phone number|"
                         r"contact number|support number|password|download)\b")
EVENTS = re.compile(r"\b(events?|summit|conference|webinars?|awards?|of the year|(partner|user) day|"
                    r"(day|summit|event|conference|awards?) 20[2-3]\d)\b")

# --- other meanings of the topic words, and searches nobody would turn into a business page
ENTERTAINMENT = re.compile(r"\b(drama|movies?|episodes?|series|season|dailymotion|netflix|youtube|tiktok|songs?|lyrics|"
                           r"anime|manga|kiss\w*|nsfw|porn\w*|nude|onlyfans|sex\w*|celebrit\w*|meme|memes)\b")
INVESTING = re.compile(r"\b(etfs?|stocks?|shares|ipo|invest(ing|ment|ments|or|ors)?|funding|market size|"
                       r"private equity|private credit|private banking|hedge funds?|crypto|token price)\b")
COMPANY_LOOKUP = re.compile(r"\b(private limited|pvt|ltd|llc|incorporated|corp)\b")

# --- countries and big non-US cities, including names in their own language
COUNTRIES = re.compile(r"\b(" + "|".join([
    "egypt", "morocco", "tunisia", "algeria", "ghana", "ethiopia", "uganda", "tanzania", "rwanda", "zimbabwe",
    "indonesia", "jakarta", "vietnam", "thailand", "bangkok", "korea", "seoul", "taiwan", "sri lanka", "bangladesh",
    "nepal", "israel", "tel aviv", "turkey", "turkiye", "istanbul", "greece", "athens", "cyprus", "malta",
    "czech", "prague", "slovakia", "hungary", "budapest", "romania", "bucharest", "bulgaria", "serbia", "croatia",
    "slovenia", "ukraine", "kyiv", "russia", "moscow", "estonia", "latvia", "lithuania", "iceland", "luxembourg",
    "peru", "lima", "ecuador", "venezuela", "uruguay", "paraguay", "bolivia", "costa rica", "panama", "guatemala",
    "puerto rico", "jamaica", "trinidad",
    # native-language names
    "deutschland", "nederland", "belgie", "belgië", "belgique", "italia", "espana", "españa", "norge", "sverige",
    "danmark", "suomi", "polska", "schweiz", "suisse", "osterreich", "österreich", "brasil", "méxico", "nippon",
    "munchen", "münchen", "koln", "köln", "dusseldorf", "düsseldorf", "stuttgart", "wien", "zürich", "geneve",
    "genève", "bruxelles", "brussel", "gent", "antwerpen", "milano", "roma", "torino", "lisboa", "porto",
    "warszawa", "krakow", "praha", "kobenhavn", "göteborg", "goteborg", "malmo", "malmö", "bergen", "aarhus",
    "groningen", "breda", "tilburg", "arnhem", "nijmegen", "zwolle", "leiden", "haarlem", "almere",
]) + r")\b")


def exclusion_reason(k: str, seed: str) -> str | None:
    """Why a keyword should be left out of a US business's content plan, or None to keep it."""
    if k == seed:
        return None
    if JOB_SEEKER.search(k) and not JOB_SEEKER.search(seed):
        return "Job seekers & students"
    words = set(re.findall(r"[\w'’]+", k))
    if (words & FOREIGN_WORDS and not (set(re.findall(r"[\w'’]+", seed)) & FOREIGN_WORDS)) \
            or re.search(r"[^\x00-\x7f\u00c0-\u024f’–—]", k):
        return "Other languages"
    if (NON_US_PLACES.search(k) and not NON_US_PLACES.search(seed)) or (COUNTRIES.search(k) and not COUNTRIES.search(seed)):
        return "Outside the US"
    if ENTERTAINMENT.search(k) and not ENTERTAINMENT.search(seed):
        return "Entertainment & adult"
    if INVESTING.search(k) and not INVESTING.search(seed):
        return "Investing & finance"
    if COMPANY_LOOKUP.search(k) and not COMPANY_LOOKUP.search(seed):
        return "Company name lookups"
    if ACCOUNT_NAV.search(k) and not ACCOUNT_NAV.search(seed):
        return "Logins, logos & account help"
    if EVENTS.search(k) and not EVENTS.search(seed):
        return "Events & news"
    return None


# role/business words that don't say what the topic is about ("consultant" in "revops consultant")
GENERIC = {"consultant", "consultants", "consulting", "agency", "agencies", "company", "companies", "services",
           "service", "expert", "experts", "specialist", "specialists", "firm", "firms", "freelancer", "coach",
           "coaching", "software", "tool", "tools", "platform", "app", "solutions", "provider", "providers",
           "contractor", "contractors", "near", "me", "best", "top", "for", "the", "a", "an", "and", "of", "in"}


def _stem(t: str) -> str:
    return re.sub(r"(ies|es|s|ing|ed)$", "", t)[:7]


def lacks_topic(k: str, seed: str) -> bool:
    """True when the search never mentions what the topic is about (e.g. 'what makes a good consultant' for 'revops consultant')."""
    core = [t for t in seed.split() if t not in GENERIC]
    if not core or k == seed:
        return False
    words = re.findall(r"[a-z0-9]+", k)
    roots = {w[:5] for w in words if len(w) > 3}

    def has(t):  # short words (ai, seo, crm) must match exactly; longer ones by root (plumber ~ plumbing)
        return t in words if len(t) <= 3 else t[:5] in roots
    return not all(has(t) for t in core)


def is_location(k: str, seed: str) -> bool:
    return bool((US_PLACES.search(k) and not US_PLACES.search(seed)) or NEAR_ME.search(k))


def theme_of(k: str, seed: str) -> str | None:
    if is_location(k, seed):
        return "Locations"
    rest = re.sub(r"\b" + re.escape(seed) + r"\b", " ", k)
    for name, rx in THEMES:
        if rx.search(k) and (rx.search(rest) or not rx.search(seed)):
            return name
    return None
