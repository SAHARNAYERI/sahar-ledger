import json
from dataclasses import dataclass
from importlib.resources import files

from qma_moneyguard.domain import Country


@dataclass(frozen=True)
class RulePack:
    country: Country
    year: int
    version: str
    currency: str
    regions: tuple[str, ...]
    metadata: dict[str, object]


def load_rule_pack(country: Country, year: int = 2026) -> RulePack:
    resource = files("qma_moneyguard.rulepacks").joinpath(country.lower(), f"{year}.json")
    if not resource.is_file():
        raise ValueError(f"No rule pack for {country}/{year}")
    data = json.loads(resource.read_text(encoding="utf-8"))
    return RulePack(
        country=Country(data["country"]),
        year=data["year"],
        version=data["version"],
        currency=data["currency"],
        regions=tuple(data["regions"]),
        metadata=data["metadata"],
    )


def validate_region(country: Country, region: str) -> None:
    if region not in load_rule_pack(country).regions:
        raise ValueError(f"Invalid region {region} for {country}")


def region_options(country: Country) -> list[dict[str, str]]:
    resource = files("qma_moneyguard.rulepacks").joinpath("regions.json")
    data = json.loads(resource.read_text(encoding="utf-8"))
    allowed = set(load_rule_pack(country).regions)
    return [
        {"code": code, "name": name, "timezone": timezone}
        for code, name, timezone in data[country.value]
        if code in allowed
    ]
