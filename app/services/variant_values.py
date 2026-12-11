from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import cast

from app.services.sizes import SizeSystem, normalize_size

BARE_NUMBER_RE = re.compile(r"^\d+(?:[.,]\d+)?$")
LENGTH_RE = re.compile(
    r"^(?P<value>\d+(?:[.,]\d+)?)\s*"
    r"(?P<unit>m|meter|meters|metre|metres|ft|feet|foot|')$",
    re.IGNORECASE,
)
LENGTH_IN_TEXT_RE = re.compile(
    r"(?<![\w.])(?P<value>\d+(?:[.,]\d+)?)\s*"
    r"(?P<unit>m|meter|meters|metre|metres|ft|feet|foot)\b",
    re.IGNORECASE,
)
FEET_TO_METRES = Decimal("0.3048")


@dataclass(slots=True, frozen=True)
class VariantValue:
    kind: str
    value: str
    unit: str | None
    label: str


@dataclass(slots=True, frozen=True)
class CategoryVariantSchema:
    kind: str
    unit: str | None
    attribute_kinds: tuple[str, ...] = ()


CATEGORY_SCHEMAS: dict[str, CategoryVariantSchema] = {
    "climbing-shoes": CategoryVariantSchema(kind="size", unit="EU"),
    "ropes": CategoryVariantSchema(
        kind="length",
        unit="m",
        attribute_kinds=("length",),
    ),
}


def category_variant_schema(slug: str | None) -> CategoryVariantSchema | None:
    if not slug:
        return None
    return CATEGORY_SCHEMAS.get(slug)


@dataclass(slots=True, frozen=True)
class ParsedLength:
    value: str
    unit: str
    label: str


def normalize_variant_label(
    label: str,
    *,
    category_slug: str | None = None,
) -> VariantValue | None:
    """Return a normalized kind/value/unit for a shop variant label."""
    text = " ".join(label.split())
    if not text:
        return None

    schema = CATEGORY_SCHEMAS.get(category_slug or "")
    expects_length = schema is not None and schema.kind == "length"

    parsed = parse_length(text, allow_bare=expects_length)
    if parsed is not None:
        return VariantValue(
            kind="length",
            value=parsed.value,
            unit=parsed.unit,
            label=text,
        )

    if expects_length:
        # A rope offer can contain a non-length label such as "One size".
        # Keep it out of the length facets rather than treating it as metres.
        return VariantValue(kind="size", value=text, unit=None, label=text)

    system: SizeSystem = "EU"
    if schema is not None and schema.unit in {"EU", "UK", "US"}:
        system = cast(SizeSystem, schema.unit)
    normalized = normalize_size(text, system=system) or text
    return VariantValue(
        kind=schema.kind if schema is not None else "size",
        value=normalized,
        unit=schema.unit if schema is not None else "EU",
        label=text,
    )


def parse_length(value: str, *, allow_bare: bool = False) -> ParsedLength | None:
    text = " ".join(value.split())
    if not text:
        return None

    match = LENGTH_RE.fullmatch(text)
    if match is None:
        if not allow_bare or BARE_NUMBER_RE.fullmatch(text) is None:
            return None
        number = _decimal(text)
        if number is None:
            return None
        return ParsedLength(
            value=_format_value(number),
            unit="m",
            label=text,
        )

    number = _decimal(match.group("value"))
    if number is None:
        return None
    unit = match.group("unit").casefold()
    if unit in {"ft", "feet", "foot", "'"}:
        metres = (number * FEET_TO_METRES).quantize(
            Decimal(1),
            rounding=ROUND_HALF_UP,
        )
        return ParsedLength(
            value=_format_value(metres),
            unit="m",
            label=text,
        )
    return ParsedLength(
        value=_format_value(number),
        unit="m",
        label=text,
    )


def canonical_filter_value(kind: str, value: str) -> str | None:
    """Canonicalize a query-string filter value for a variant kind."""
    text = " ".join(str(value).split())
    if not text:
        return None
    if kind == "length":
        parsed = parse_length(text, allow_bare=True)
        return parsed.value if parsed is not None else None
    if kind == "size":
        return normalize_size(text, system="EU")
    return text


def extract_title_lengths(title: str) -> list[str]:
    """Extract canonical rope lengths mentioned in a product title."""
    lengths: list[str] = []
    for match in LENGTH_IN_TEXT_RE.finditer(title):
        parsed = parse_length(f"{match.group('value')} {match.group('unit')}")
        if parsed is None or parsed.value in lengths:
            continue
        lengths.append(parsed.value)
    return lengths


def variant_sort_key(value: str) -> tuple[int, float, str]:
    try:
        return (0, float(value), value)
    except ValueError:
        return (1, 0.0, value)


def _decimal(value: str) -> Decimal | None:
    try:
        result = Decimal(value.replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and result > 0 else None


def _format_value(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
