import pytest

from app.services.sizes import normalize_size, normalize_sizes, validate_sizes


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("EU 36", "36"),
        ("EU 36 1/2", "36.5"),
        ("EU 36 2/3", "36.5"),
        ("EU 37 1/3", "37.5"),
        ("EUR 43 1/4", "43.5"),
        ("34,5", "34.5"),
        ("34.3", "34.5"),
        ("EUR 34.5 (UK 2)", "34.5"),
        ("UK 10 (EUR 45)", "45"),
        ("38 (UK5)", "38"),
        ("42.6 (UK 8.5)", "42.5"),
        ("M", "M"),
        ("XS/S", "XS/S"),
        ("22 L", "22 L"),
        ("27/28", "27/28"),
        ("Yksi koko sopii kaikille", "Yksi koko sopii kaikille"),
    ],
)
def test_normalize_size(raw: str, expected: str) -> None:
    assert normalize_size(raw) == expected


@pytest.mark.parametrize(
    ("raw", "system", "expected"),
    [
        ("3", "UK", "35.5"),
        ("3.5", "UK", "36"),
        ("14.5", "UK", "50.5"),
        ("3", None, "3"),
        ("3", "EU", "3"),
    ],
)
def test_normalize_size_with_default_system(
    raw: str,
    system: str | None,
    expected: str,
) -> None:
    assert normalize_size(raw, system=system) == expected


def test_normalize_sizes_deduplicates_and_sorts() -> None:
    sizes = normalize_sizes(["EU 37 1/3", "EU 37 1/2", "M", "40", "EU 36"])

    assert sizes == ["36", "37.5", "40", "M"]


def test_normalize_sizes_skips_empty_values() -> None:
    assert normalize_sizes(["", "  ", "40", None]) == ["40"]


def test_normalize_sizes_orders_rope_lengths_numerically() -> None:
    assert normalize_sizes(["100 m", "70 m", "50 m"]) == ["50 m", "70 m", "100 m"]


@pytest.mark.parametrize(
    "value",
    ["EU 36", "36 1/2", "34,5", "34.3", "UK 3.5"],
)
def test_validate_sizes_rejects_legacy_formats(value: str) -> None:
    with pytest.raises(ValueError):
        validate_sizes([value])


def test_validate_sizes_accepts_canonical_and_non_shoe_labels() -> None:
    assert validate_sizes(["36", "36.5", "M", "27/28"]) == [
        "36",
        "36.5",
        "M",
        "27/28",
    ]


def test_validate_sizes_rejects_non_strings() -> None:
    with pytest.raises(ValueError):
        validate_sizes([40])
