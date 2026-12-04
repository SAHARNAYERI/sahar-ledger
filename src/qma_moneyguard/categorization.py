import re
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class CategorySuggestion:
    category_code: str
    confidence: Decimal
    reason: str
    alternatives: tuple[str, ...] = ()
    needs_review: bool = False
    question: str | None = None


KEYWORDS: dict[str, tuple[str, ...]] = {
    "housing.rent": ("rent", "property management", "landlord", "rental payment"),
    "housing.mortgage": ("mortgage", "home loan"),
    "housing.utilities": (
        "hydro",
        "electric",
        "utility",
        "water bill",
        "enbridge",
    ),
    "housing.internet_phone": (
        "internet",
        "mobile phone",
        "wireless",
        "rogers",
        "bell canada",
        "telus",
        "verizon",
        "at&t",
        "comcast",
    ),
    "housing.maintenance": ("home depot", "lowes", "plumber", "electrician", "repair"),
    "food.groceries": (
        "grocery",
        "groceries",
        "fresh produce",
        "market",
        "superstore",
        "safeway",
        "save-on-foods",
        "persia foods",
        "sandy farm",
        "whole foods",
        "loblaws",
        "no frills",
        "freshco",
        "sobeys",
        "food basics",
        "farm boy",
        "instacart",
        "grocery gateway",
    ),
    "household.supplies": (
        "dollarama",
        "dollar tree",
        "household supplies",
    ),
    "food.dining": (
        "restaurant",
        "cafe",
        "mcdonald",
        "dominos",
        "starbucks",
        "tim hortons",
        "subway",
        "a&w",
        "pizza",
        "sushi",
    ),
    "food.delivery": ("doordash", "ubereats", "uber eats", "skip the dishes", "grubhub"),
    "food.coffee": ("coffee", "starbucks", "tim hortons", "bakery", "dunkin"),
    "transport.transit": ("transit", "metro", "presto", "go transit", "ttc", "amtrak"),
    "transport.rideshare": ("uber", "lyft", "taxi", "cab fare"),
    "transport.fuel": (
        "shell",
        "esso",
        "chevron",
        "petro-canada",
        "petro canada",
        "gas station",
        "fuel",
    ),
    "transport.parking": ("parking", "parkmobile", "toll", "407 etr"),
    "transport.maintenance": (
        "auto repair",
        "mechanic",
        "oil change",
        "tire",
        "mr lube",
        "jiffy lube",
    ),
    "subscriptions.streaming": ("netflix", "spotify", "disney+", "hulu", "crave"),
    "subscriptions.software": ("adobe", "icloud", "dropbox"),
    "subscriptions.membership": ("membership", "gym", "goodlife"),
    "health.medical": (
        "clinic",
        "medical",
    ),
    "health.pharmacy": ("pharmacy", "shoppers drug mart", "rexall", "prescription", "cvs"),
    "health.dental": ("dental", "dentist", "optometrist", "vision care"),
    "insurance.auto": ("icbc", "geico", "auto insurance", "car insurance"),
    "insurance.home": ("home insurance", "tenant insurance", "renters insurance"),
    "insurance.health": ("health insurance", "blue cross", "manulife health"),
    "insurance.other": ("insurance", "state farm"),
    "education": (
        "school",
        "university",
        "course",
        "tuition",
        "celtestpip",
        "musicworks",
    ),
    "personal.shopping": ("temu", "ebay", "etsy", "best buy", "ikea"),
    "personal.clothing": (
        "clothing",
        "apparel",
        "shoes",
        "zara",
        "h&m",
        "uniqlo",
        "shein",
        "winners",
        "marshalls",
        "old navy",
        "sport chek",
    ),
    "personal.care": ("salon", "barber", "spa", "beauty", "sephora"),
    "childcare": ("daycare", "child care", "babysitter", "nursery"),
    "pets": ("veterinary", "veterinarian", "pet store", "pet food", "petco"),
    "travel": ("hotel", "airbnb", "airline", "flight", "booking.com"),
    "gifts_donations": ("donation", "charity", "gift"),
    "business.supplies": (
        "office supplies",
        "staples",
        "business supplies",
        "ups store",
        "fedex office",
    ),
    "business.software": ("github", "microsoft 365", "google workspace", "saas"),
    "business.professional": ("accountant", "bookkeeping", "legal services", "law firm"),
    "debt.payment": ("loan payment", "credit card payment", "line of credit payment"),
    "entertainment": ("cinema", "movie theatre", "cineplex", "concert", "ticketmaster"),
    "taxes": ("cra payment", "irs payment", "income tax", "property tax"),
    "fees": ("fee", "charge", "commission"),
}

AMBIGUOUS_MERCHANTS: dict[str, tuple[str, ...]] = {
    "walmart": ("food.groceries", "household.supplies", "personal.clothing", "health.medical"),
    "costco": ("food.groceries", "household.supplies", "personal.clothing", "transport.fuel"),
    "amazon": ("personal.shopping", "household.supplies", "business.supplies", "education"),
    "canadian tire": ("household.supplies", "transport.maintenance", "personal.shopping"),
    "london drugs": ("health.medical", "household.supplies", "personal.shopping"),
    "target": ("food.groceries", "household.supplies", "personal.clothing"),
}

CATEGORY_EXPLANATIONS = {
    "housing.rent": "Housing rent or property-management payment",
    "housing.mortgage": "Mortgage or home-loan payment",
    "housing.utilities": "Household utility service",
    "housing.internet_phone": "Internet or phone service",
    "housing.maintenance": "Home repair or maintenance",
    "food.groceries": "Groceries and everyday food shopping",
    "household.supplies": "Household goods and general home shopping",
    "food.dining": "Restaurant, delivery, or prepared food",
    "food.delivery": "Meal delivery ordered through an app or restaurant",
    "food.coffee": "Coffee, bakery, or snack purchase",
    "transport.transit": "Public transit or ride service",
    "transport.rideshare": "Taxi, Uber, Lyft, or another ride service",
    "transport.fuel": "Fuel or gas-station purchase",
    "transport.parking": "Parking or road toll",
    "transport.maintenance": "Vehicle repair or maintenance",
    "subscriptions.streaming": "Video, music, or media subscription",
    "subscriptions.software": "Software or cloud-service subscription",
    "subscriptions.membership": "Recurring membership or club payment",
    "health.medical": "Pharmacy, medical, or dental expense",
    "health.pharmacy": "Pharmacy or prescription purchase",
    "health.dental": "Dental, vision, or related care",
    "insurance.auto": "Vehicle insurance premium",
    "insurance.home": "Home, tenant, or renters insurance",
    "insurance.health": "Health insurance premium",
    "insurance.other": "Insurance premium or policy payment",
    "education": "Education, course, test, or learning expense",
    "personal.shopping": "General personal shopping",
    "personal.clothing": "Clothing or apparel purchase",
    "personal.care": "Personal care or beauty expense",
    "business.supplies": "Business, shipping, or office supplies",
    "business.software": "Business software or online service",
    "business.professional": "Professional business service",
    "debt.payment": "Loan, credit-card, or line-of-credit payment",
    "entertainment": "Entertainment, cinema, concert, or event spending",
    "taxes": "Government or property-tax payment",
    "fees": "Bank or service fee",
    "uncategorized": "No category has been confirmed",
    "other": "No reliable merchant rule matched; review if needed",
}


def merchant_key(value: str | None) -> str:
    """Return a stable, privacy-preserving local key for a merchant rule."""

    label = merchant_label(value).casefold()
    family = next((name for name in AMBIGUOUS_MERCHANTS if name in label), None)
    return re.sub(r"[^a-z0-9]", "", family or label)[:180]


def is_multi_purpose_merchant(value: str | None) -> bool:
    label = merchant_label(value).casefold()
    return any(name in label for name in AMBIGUOUS_MERCHANTS)


def merchant_label(value: str | None) -> str:
    text = " ".join((value or "Unknown merchant").strip().split())
    text = re.sub(r"(?i)^klarna\s*\*\s*", "", text)
    text = re.sub(
        r"(?i)^(?:contactless interac purchase|visa debit purchase)\s*-?\s*\d*\s*",
        "",
        text,
    )
    text = re.sub(r"\s*#?\d{2,6}$", "", text).strip(" -*")
    return text or "Unknown merchant"


def suggest_category(merchant: str | None, description: str | None) -> CategorySuggestion | None:
    merchant_text = (merchant or "").casefold()
    haystack = f"{merchant or ''} {description or ''}".casefold()
    matches = [
        (code, keyword)
        for code, keywords in KEYWORDS.items()
        for keyword in keywords
        if keyword in haystack
    ]
    ambiguous = next(
        (
            (name, alternatives)
            for name, alternatives in AMBIGUOUS_MERCHANTS.items()
            if name in merchant_text
        ),
        None,
    )
    if ambiguous:
        name, alternatives = ambiguous
        specific = [match for match in matches if match[1] != name]
        if specific:
            code, keyword = max(specific, key=lambda item: len(item[1]))
            return CategorySuggestion(
                code,
                Decimal("0.90"),
                f"{CATEGORY_EXPLANATIONS.get(code, 'Merchant detail matched')}; "
                f"purchase detail matched: {keyword}",
            )
        label = merchant_label(merchant)
        return CategorySuggestion(
            "other",
            Decimal("0.40"),
            f"{label} sells products from several spending categories",
            alternatives=alternatives,
            needs_review=True,
            question=f"What did you buy at {label}?",
        )
    if not matches:
        return CategorySuggestion(
            "other",
            Decimal("0.35"),
            CATEGORY_EXPLANATIONS["other"],
            alternatives=(
                "food.groceries",
                "food.dining",
                "household.supplies",
                "personal.clothing",
                "personal.shopping",
                "transport.fuel",
            ),
            needs_review=True,
            question=f"What was this purchase from {merchant_label(merchant)} for?",
        )
    code, keyword = max(matches, key=lambda item: len(item[1]))
    confidence = Decimal("0.92") if keyword in (merchant or "").lower() else Decimal("0.78")
    explanation = CATEGORY_EXPLANATIONS.get(code, "Merchant rule matched")
    return CategorySuggestion(code, confidence, f"{explanation}; matched: {keyword}")
