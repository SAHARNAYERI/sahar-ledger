import json
from decimal import ROUND_HALF_UP, Decimal
from importlib.resources import files


def load_tax_pack(country: str, year: int = 2026) -> dict:
    resource = files("qma_moneyguard.taxpacks").joinpath(country.lower(), f"{year}.json")
    if not resource.is_file():
        raise ValueError(f"No tax pack for {country}/{year}")
    return json.loads(resource.read_text(encoding="utf-8"))


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def progressive_tax(income: Decimal, brackets: list[list[object]]) -> Decimal:
    tax, lower = Decimal("0"), Decimal("0")
    for upper_value, rate_value in brackets:
        upper = Decimal(str(upper_value)) if upper_value is not None else income
        taxable = max(Decimal("0"), min(income, upper) - lower)
        tax += taxable * Decimal(str(rate_value))
        if income <= upper:
            break
        lower = upper
    return money(tax)


class TaxEstimator:
    def estimate(
        self,
        country: str,
        region: str,
        gross_income: Decimal,
        employment_type: str = "employee",
        filing_status: str = "single",
        deductions: Decimal = Decimal("0"),
        year: int = 2026,
    ) -> dict[str, object]:
        if gross_income < 0 or deductions < 0:
            raise ValueError("Income and deductions cannot be negative")
        pack = load_tax_pack(country, year)
        if country == "CA":
            result = self._canada(pack, region, gross_income, employment_type, deductions)
        else:
            result = self._usa(
                pack, region, gross_income, employment_type, filing_status, deductions
            )
        result.update(
            {
                "country": country,
                "region": region,
                "year": year,
                "currency": pack["currency"],
                "rule_pack_version": pack["version"],
                "effective_from": pack.get("effective_from"),
                "verified_on": pack.get("verified_on"),
                "sources": pack["sources"],
                "disclaimer": (
                    f"2026 rules verified {pack.get('verified_on', 'against official sources')}. "
                    "Planning estimate only; credits, surtaxes, deductions and special situations "
                    "may materially change actual tax."
                ),
            }
        )
        return result

    def _canada(
        self, pack: dict, region: str, gross: Decimal, employment_type: str, deductions: Decimal
    ) -> dict[str, object]:
        payroll = pack["payroll"]
        multiplier = Decimal("2") if employment_type == "self_employed" else Decimal("1")
        cpp = (
            min(
                max(gross - Decimal(str(payroll["cpp_exemption"])), Decimal("0")),
                Decimal(str(payroll["cpp_ympe"] - payroll["cpp_exemption"])),
            )
            * Decimal(str(payroll["cpp_rate"]))
            * multiplier
        )
        cpp2 = (
            min(
                max(gross - Decimal(str(payroll["cpp_ympe"])), Decimal("0")),
                Decimal(str(payroll["cpp2_yampe"] - payroll["cpp_ympe"])),
            )
            * Decimal(str(payroll["cpp2_rate"]))
            * multiplier
        )
        ei = (
            Decimal("0")
            if employment_type == "self_employed"
            else min(gross, Decimal(str(payroll["ei_max_earnings"])))
            * Decimal(str(payroll["ei_rate"]))
        )
        taxable = max(Decimal("0"), gross - deductions)
        federal = progressive_tax(taxable, pack["federal"]["brackets"])
        credit_base = (
            Decimal(str(pack["federal"]["basic_personal_amount"]))
            + min(gross, Decimal(str(pack["federal"]["employment_amount"])))
            + cpp / multiplier
            + ei
        )
        federal = max(
            Decimal("0"), federal - credit_base * Decimal(str(pack["federal"]["credit_rate"]))
        )
        regional_supported = region in pack["regions"]
        regional = (
            progressive_tax(taxable, pack["regions"][region])
            if regional_supported
            else Decimal("0")
        )
        payroll_total = cpp + cpp2 + ei
        total = federal + regional + payroll_total
        reserve = total / gross * Decimal("100") if gross else Decimal("0")
        return {
            "gross_income": money(gross),
            "taxable_income": money(taxable),
            "federal_tax": money(federal),
            "regional_tax": money(regional) if regional_supported else None,
            "regional_supported": regional_supported,
            "payroll_contributions": money(payroll_total),
            "total_estimated_tax": money(total),
            "take_home": money(gross - total),
            "effective_rate": money(reserve),
            "self_employed_reserve_rate": money(
                min(
                    Decimal("50"),
                    reserve
                    + (Decimal("5") if employment_type == "self_employed" else Decimal("0")),
                )
            ),
        }

    def _usa(
        self,
        pack: dict,
        region: str,
        gross: Decimal,
        employment_type: str,
        filing_status: str,
        deductions: Decimal,
    ) -> dict[str, object]:
        if filing_status not in pack["filing_statuses"]:
            raise ValueError("Unsupported filing status")
        status = pack["filing_statuses"][filing_status]
        taxable = max(Decimal("0"), gross - max(deductions, Decimal(str(status["deduction"]))))
        federal = progressive_tax(taxable, status["brackets"])
        payroll = pack["payroll"]
        factor = Decimal("2") if employment_type == "self_employed" else Decimal("1")
        social = (
            min(gross, Decimal(str(payroll["social_security_wage_base"])))
            * Decimal(str(payroll["social_security_rate"]))
            * factor
        )
        medicare = gross * Decimal(str(payroll["medicare_rate"])) * factor + max(
            Decimal("0"), gross - Decimal(str(payroll["additional_medicare_threshold"]))
        ) * Decimal(str(payroll["additional_medicare_rate"]))
        regional_supported = region in pack["regions"]
        regional = (
            progressive_tax(taxable, pack["regions"][region])
            if regional_supported
            else Decimal("0")
        )
        total = federal + social + medicare + regional
        rate = total / gross * Decimal("100") if gross else Decimal("0")
        return {
            "gross_income": money(gross),
            "taxable_income": money(taxable),
            "federal_tax": money(federal),
            "regional_tax": money(regional) if regional_supported else None,
            "regional_supported": regional_supported,
            "payroll_contributions": money(social + medicare),
            "total_estimated_tax": money(total),
            "take_home": money(gross - total),
            "effective_rate": money(rate),
            "self_employed_reserve_rate": money(
                min(
                    Decimal("50"),
                    rate + (Decimal("5") if employment_type == "self_employed" else Decimal("0")),
                )
            ),
        }
