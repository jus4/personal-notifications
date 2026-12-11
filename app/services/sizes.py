from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

SizeSystem = Literal["EU", "UK", "US"]

# Bergfreunde's Five Ten size table maps UK half sizes to EU sizes.
# Values are already rounded to the nearest half size used by the application.
UK_TO_EU: dict[Decimal, Decimal] = {
    Decimal("2.5"): Decimal(35),
    Decimal(3): Decimal("35.5"),
    Decimal("3.5"): Decimal(36),
    Decimal(4): Decimal("36.5"),
    Decimal("4.5"): Decimal("37.5"),
    Decimal(5): Decimal(38),
    Decimal("5.5"): Decimal("38.5"),
    Decimal(6): Decimal("39.5"),
    Decimal("6.5"): Decimal(40),
    Decimal(7): Decimal("40.5"),
    Decimal("7.5"): Decimal("41.5"),
    Decimal(8): Decimal(42),
    Decimal("8.5"): Decimal("42.5"),
    Decimal(9): Decimal("43.5"),
    Decimal("9.5"): Decimal(44),
    Decimal(10): Decimal("44.5"),
    Decimal("10.5"): Decimal("45.5"),
    Decimal(11): Decimal(46),
    Decimal("11.5"): Decimal("46.5"),
    Decimal(12): Decimal("47.5"),
    Decimal("12.5"): Decimal(48),
    Decimal(13): Decimal("48.5"),
    Decimal("13.5"): Decimal("49.5"),
    Decimal(14): Decimal(50),
    Decimal("14.5"): Decimal("50.5"),
    Decimal(15): Decimal("51.5"),
    Decimal(16): Decimal("52.5"),
    Decimal(17): Decimal("53.5"),
    Decimal(18): Decimal("54.5"),
}

_NUMBER_PATTERN = r"\d+(?:[.,]\d+)?(?:\s+\d+\s*/\s*\d+)?"
_SYSTEM_RE = re.compile(r"\b(EUR|EU|UK|US)\b", re.IGNORECASE)
_BARE_NUMBER_RE = re.compile(rf"^(?P<value>{_NUMBER_PATTERN})$")
_OUTER_NUMBER_RE = re.compile(rf"^(?P<value>{_NUMBER_PATTERN})\s*\([^)]*\)$")
_FRACTION_RE = re.compile(r"\d+\s+\d+\s*/\s*\d+")
_COMMA_DECIMAL_RE = re.compile(r"^\d+,\d+$")
_NUMERIC_RE = re.compile(r"^\d+(?:\.\d+)?$")
_HALF_SIZE_RE = re.compile(r"^\d+(?:\.5)?$")
_NUMBER_PARTS_RE = re.compile(
    r"^(?P<whole>\d+)"
    r"(?:[.,](?P<decimal>\d+))?"
    r"(?:\s+(?P<numerator>\d+)\s*/\s*(?P<denominator>\d+))?$"
)
_NUMERIC_LENGTH_PREFIX_RE = re.compile(
    r"^(?P<value>\d+(?:[.,]\d+)?)\s*"
    r"(?:m|meter|meters|metre|metres|ft|feet|foot)\b",
    re.IGNORECASE,
)


def normalize_size(value: str, *, system: SizeSystem | None = None) -> str | None:
    """Return a canonical EU shoe size, or the original non-size label."""
    if not isinstance(value, str):
        return None

    text = " ".join(value.split())
    if not text:
        return None

    parsed = _extract_size(text, system)
    if parsed is None:
        return text

    number, number_system = parsed
    converted = _convert_to_eu(number, number_system)
    if converted is None:
        return text
    return _format_half_size(converted)


def normalize_sizes(
    values: Iterable[object],
    *,
    system: SizeSystem | None = None,
) -> list[str]:
    """Normalize, deduplicate, and sort a list of size labels."""
    normalized: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        size = normalize_size(value, system=system)
        if size is None or size in normalized:
            continue
        normalized.append(size)
    return sorted(normalized, key=size_sort_key)


def validate_sizes(values: Iterable[object]) -> list[str]:
    """Validate that shoe-size entries are canonical EU half sizes."""
    validated: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError(f"Size {value!r} must be a string")  # noqa: TRY004

        cleaned = " ".join(value.split())
        if not cleaned:
            continue
        if _SYSTEM_RE.search(cleaned):
            raise ValueError(f"Size {value!r} still contains a size-system prefix")
        if _FRACTION_RE.search(cleaned):
            raise ValueError(f"Size {value!r} still contains a fraction")
        if _COMMA_DECIMAL_RE.fullmatch(cleaned):
            raise ValueError(f"Size {value!r} still uses a comma decimal")
        if _NUMERIC_RE.fullmatch(cleaned) and not _HALF_SIZE_RE.fullmatch(cleaned):
            raise ValueError(f"Size {value!r} is not an EU half size")
        validated.append(cleaned)
    return validated


def size_sort_key(value: str) -> tuple[int, float, str]:
    length_match = _NUMERIC_LENGTH_PREFIX_RE.match(value.strip())
    if length_match is not None:
        try:
            return (0, float(length_match.group("value").replace(",", ".")), value)
        except ValueError:
            pass
    try:
        return (0, float(value), value)
    except ValueError:
        return (1, 0.0, value)


def _extract_size(
    text: str,
    default_system: SizeSystem | None,
) -> tuple[Decimal, SizeSystem] | None:
    eu = _find_system_number(text, ("EUR", "EU"))
    if eu is not None:
        return eu, "EU"

    outer = _OUTER_NUMBER_RE.fullmatch(text)
    if outer is not None:
        number = _parse_number(outer.group("value"))
        return (number, "EU") if number is not None else None

    uk = _find_system_number(text, ("UK",))
    if uk is not None:
        return uk, "UK"

    us = _find_system_number(text, ("US",))
    if us is not None:
        return us, "US"

    bare = _BARE_NUMBER_RE.fullmatch(text)
    if bare is not None:
        number = _parse_number(bare.group("value"))
        return (number, default_system or "EU") if number is not None else None

    return None


def _find_system_number(
    text: str,
    systems: tuple[str, ...],
) -> Decimal | None:
    for system in systems:
        match = re.search(
            rf"\b{system}\b\s*(?P<value>{_NUMBER_PATTERN})",
            text,
            re.IGNORECASE,
        )
        if match is None:
            continue
        number = _parse_number(match.group("value"))
        if number is not None:
            return number
    return None


def _parse_number(value: str) -> Decimal | None:
    match = _NUMBER_PARTS_RE.fullmatch(value.strip())
    if match is None:
        return None

    try:
        number = Decimal(match.group("whole"))
        decimal_part = match.group("decimal")
        if decimal_part is not None:
            number += Decimal(f"0.{decimal_part}")
        elif match.group("numerator") is not None:
            denominator = Decimal(match.group("denominator"))
            if denominator == 0:
                return None
            number += Decimal(match.group("numerator")) / denominator
    except (InvalidOperation, ValueError):
        return None

    return number if number.is_finite() else None


def _convert_to_eu(number: Decimal, system: SizeSystem) -> Decimal | None:
    if system == "EU":
        return number
    if system == "UK":
        return UK_TO_EU.get(number)
    # US sizes are not present in the current sources. Preserve them rather
    # than applying an incorrect men's/women's conversion table.
    return None


def _format_half_size(value: Decimal) -> str:
    rounded = (value * 2).quantize(Decimal(1), rounding=ROUND_HALF_UP) / 2
    if rounded == rounded.to_integral_value():
        return str(int(rounded))
    return f"{rounded:.1f}"
