from app.services.variant_values import (
    canonical_filter_value,
    extract_title_lengths,
    normalize_variant_label,
    parse_length,
    variant_sort_key,
)


def _value(text: str, *, allow_bare: bool = False) -> str | None:
    parsed = parse_length(text, allow_bare=allow_bare)
    return parsed.value if parsed is not None else None


def test_parse_length_normalizes_metres_and_feet() -> None:
    assert _value("50 m") == "50"
    assert _value("50m") == "50"
    assert _value("70 M") == "70"
    assert _value("164 ft") == "50"
    assert _value("196 ft") == "60"
    assert _value("164'") == "50"
    assert _value("9.8 mm") is None
    assert _value("50", allow_bare=True) == "50"
    assert _value("50") is None


def test_normalize_variant_label_uses_category_for_bare_numbers() -> None:
    rope = normalize_variant_label("70", category_slug="ropes")
    shoe = normalize_variant_label("43", category_slug="climbing-shoes")
    unknown = normalize_variant_label("43")

    assert rope is not None
    assert (rope.kind, rope.value, rope.unit) == ("length", "70", "m")
    assert shoe is not None
    assert (shoe.kind, shoe.value, shoe.unit) == ("size", "43", "EU")
    assert unknown is not None
    assert (unknown.kind, unknown.value, unknown.unit) == ("size", "43", "EU")


def test_normalize_variant_label_detects_length_without_category() -> None:
    value = normalize_variant_label("50 m")

    assert value is not None
    assert (value.kind, value.value, value.unit) == ("length", "50", "m")


def test_extract_title_lengths_ignores_diameter() -> None:
    assert extract_title_lengths("Mammut Crag Classic 9.8 mm köysi") == []
    assert extract_title_lengths("Beal Opera 8.5 mm 70 m köysi") == ["70"]
    assert extract_title_lengths("Rope 50m / 164 ft") == ["50"]
    assert extract_title_lengths("Rope 50 m ja 60 m") == ["50", "60"]


def test_canonical_filter_value() -> None:
    assert canonical_filter_value("length", "70") == "70"
    assert canonical_filter_value("length", "70 m") == "70"
    assert canonical_filter_value("length", "164 ft") == "50"
    assert canonical_filter_value("length", "wide") is None


def test_variant_sort_key_orders_lengths_numerically() -> None:
    values = ["100", "70", "50", "80"]
    assert sorted(values, key=variant_sort_key) == ["50", "70", "80", "100"]
