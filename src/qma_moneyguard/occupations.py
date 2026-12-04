"""Occupation metadata used for onboarding and deduction suggestions, never tax rates."""

OCCUPATIONS: tuple[dict[str, object], ...] = (
    {"code": "employee_general", "name": "General employee", "expense_hints": ()},
    {
        "code": "technology",
        "name": "Technology & software",
        "expense_hints": ("business.software", "business.supplies"),
    },
    {
        "code": "healthcare",
        "name": "Healthcare & medical",
        "expense_hints": ("education", "business.supplies"),
    },
    {
        "code": "construction",
        "name": "Construction & trades",
        "expense_hints": ("business.supplies", "transport.maintenance"),
    },
    {
        "code": "driver_delivery",
        "name": "Driving & delivery",
        "expense_hints": ("transport.fuel", "transport.maintenance", "transport.parking"),
    },
    {"code": "retail", "name": "Retail & sales", "expense_hints": ("business.supplies",)},
    {
        "code": "food_service",
        "name": "Restaurant & food service",
        "expense_hints": ("business.supplies",),
    },
    {
        "code": "beauty",
        "name": "Beauty & personal services",
        "expense_hints": ("business.supplies", "business.professional"),
    },
    {
        "code": "real_estate",
        "name": "Real estate",
        "expense_hints": ("transport.fuel", "business.professional", "business.software"),
    },
    {
        "code": "finance",
        "name": "Accounting & finance",
        "expense_hints": ("business.software", "education"),
    },
    {"code": "education", "name": "Education", "expense_hints": ("education", "business.supplies")},
    {
        "code": "creative",
        "name": "Art, photography & content",
        "expense_hints": ("business.software", "business.supplies"),
    },
    {
        "code": "agriculture",
        "name": "Agriculture",
        "expense_hints": ("business.supplies", "transport.fuel"),
    },
    {
        "code": "consulting",
        "name": "Consulting",
        "expense_hints": ("business.professional", "business.software"),
    },
    {
        "code": "home_services",
        "name": "Home services",
        "expense_hints": ("business.supplies", "transport.fuel"),
    },
    {"code": "retired", "name": "Retired", "expense_hints": ()},
    {"code": "student", "name": "Student", "expense_hints": ("education",)},
    {"code": "other", "name": "Other", "expense_hints": ()},
)

OCCUPATION_CODES = frozenset(str(item["code"]) for item in OCCUPATIONS)
