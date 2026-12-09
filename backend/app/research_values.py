import re
from decimal import Decimal, InvalidOperation

# These are explicit common units, not an inference from an unqualified number.
MEASUREMENT = re.compile(
    r"(?<![\w.,])([+-]?\d+(?:[.,]\d+|[ \u00a0]\d{3})*)\s*"
    r"(kilomet(?:er|re)s?\s+per\s+second|met(?:er|re)s?\s+per\s+second|km/s|m/s|"
    r"degrees?\s+celsius|°\s*c|metric\s+tons?|tonnes?|tons?|kilograms?|kg|"
    r"kilomet(?:er|re)s?|km|met(?:er|re)s?|m|percent|procent)\b"
    r"|(?<![\w.,])([+-]?\d+(?:[.,]\d+)*)\s*(%)",
    re.I,
)


def quantities(text: str) -> list[tuple[str, Decimal]]:
    result = []
    for match in MEASUREMENT.finditer(text):
        raw, unit = match.group(1, 2) if match[1] else match.group(3, 4)
        raw = re.sub(r"\s+", "", raw)
        if "," in raw and "." in raw:
            separator = "," if raw.rfind(",") < raw.rfind(".") else "."
            raw = raw.replace(separator, "").replace(",", ".")
        elif "," in raw:
            raw = (
                raw.replace(",", "")
                if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+", raw)
                else raw.replace(",", ".")
            )
        unit = "".join(unit.lower().split())
        try:
            amount = Decimal(raw)
        except InvalidOperation:
            continue
        if unit in {
            "km/s",
            "kilometerpersecond",
            "kilometerspersecond",
            "kilometrepersecond",
            "kilometrespersecond",
        }:
            key, amount = "speed", amount * 1000
        elif unit == "m/s" or unit.endswith("persecond"):
            key = "speed"
        elif unit in {"km", "kilometre", "kilometres", "kilometer", "kilometers"}:
            key, amount = "distance", amount * 1000
        elif unit in {"m", "meter", "meters", "metre", "metres"}:
            key = "distance"
        elif unit in {"kg", "kilogram", "kilograms"}:
            key = "mass"
        elif unit.startswith("metricton") or unit.startswith("tonne"):
            key, amount = "mass", amount * 1000
        elif unit in {"%", "percent", "procent"}:
            key = "percent"
        elif unit in {"°c", "degreecelsius", "degreescelsius"}:
            key = "temperature"
        else:
            key = "unspecified_ton"
        result.append((key, amount))
    return result


def measurement_agrees(statement: str, observed: str, supporting: bool, fragment: str) -> bool:
    if not observed:
        return False
    expected, values = quantities(statement), quantities(observed)
    if not expected:
        return True
    if len(values) != 1:
        return False
    unit, actual = values[0]
    compatible = [value for measure, value in expected if measure == unit]
    if unit == "temperature" and any(measure != "temperature" for measure, _ in expected):
        return False
    if len(compatible) != 1:
        return False
    claimed = compatible[0]
    # Keep comparators distinct from exact claims and avoid adjudicating whole
    # ranges or relative measures from one numerical observation.
    if re.search(
        r"\b(?:at least|at most|more than|less than|minstens|maximaal|meer dan|minder dan|between|tussen)\b",
        statement,
        re.I,
    ):
        return False
    approximate = re.search(
        r"\b(?:around|about|approximately|roughly|circa|ongeveer|schatting)\b", statement, re.I
    )
    if not approximate and re.search(
        r"\b(?:estimated|approximately|around|schatting|ongeveer)\b", fragment, re.I
    ):
        return False
    tolerance = abs(claimed) * Decimal("0.05") if approximate else 0
    return (abs(actual - claimed) <= tolerance) == supporting
