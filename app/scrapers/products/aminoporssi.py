import logging
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.core.config import get_settings
from app.models.source import Source
from app.scrapers.base import (
    ProductAvailability,
    ProductSourceAdapter,
    ScrapedProduct,
    ScrapedVariant,
    summarize_variants,
)
from app.scrapers.config import resolve_http_profile
from app.scrapers.http import fetch_json, validate_url
from app.scrapers.registry import register_product_adapter
from app.services.sizes import normalize_size, normalize_sizes

logger = logging.getLogger(__name__)

DEFAULT_CURRENCY = "EUR"


@register_product_adapter
class AminoporssiProductAdapter(ProductSourceAdapter):
    key = "aminoporssi_shopify"

    async def fetch(self, source: Source, url: str) -> list[ScrapedProduct]:
        target = url or source.url
        if not target:
            raise ValueError(f"Source {source.slug!r} has no URL configured")

        validate_url(target)
        profile = resolve_http_profile(
            source,
            get_settings(),
            html=False,
            allow_default_proxy=False,
        )
        json_url = _product_json_url(target)
        payload = await fetch_json(json_url, profile=profile)

        product = self.parse(payload, target)
        if product is None:
            raise ValueError(
                f"Could not find product data for {target!r} (source {source.slug!r})"
            )
        return [product]

    @classmethod
    def parse(cls, payload: Any, url: str) -> ScrapedProduct | None:
        if not isinstance(payload, dict):
            logger.warning("Expected a Shopify product object from %s", url)
            return None

        external_id = _as_str(payload.get("id"))
        title = _as_str(payload.get("title"))
        if not external_id or not title:
            logger.warning("Could not extract product identity from %s", url)
            return None

        variants = payload.get("variants")
        if not isinstance(variants, list):
            variants = []
        options = payload.get("options")
        if not isinstance(options, list):
            options = []

        fallback_price = _price_from_cents(payload.get("price_min"))
        if fallback_price is None:
            fallback_price = _price_from_cents(payload.get("price"))
        if fallback_price is None:
            fallback_price = _min_variant_price(variants)

        scraped_variants = _scraped_variants(options, variants)
        price, price_max = summarize_variants(
            scraped_variants,
            fallback_price=fallback_price,
        )

        compare_at_price = _positive_price(payload.get("compare_at_price_min"))
        if compare_at_price is None:
            compare_at_price = _positive_price(payload.get("compare_at_price"))

        image_url = _normalize_image_url(payload.get("featured_image"))
        if image_url is None:
            image_url = _first_image(payload.get("images"))

        raw_data = cls._raw_data(
            url=url,
            payload=payload,
            external_id=external_id,
            options=options,
            variants=variants,
            price=price,
            compare_at_price=compare_at_price,
        )

        return ScrapedProduct(
            external_id=external_id,
            title=title,
            url=url,
            price=price,
            price_max=price_max,
            currency=DEFAULT_CURRENCY if price is not None else None,
            availability=_availability(payload, variants),
            image_url=image_url,
            sizes=_sizes(options),
            variants=scraped_variants,
            raw_data=raw_data,
        )

    @staticmethod
    def _raw_data(
        *,
        url: str,
        payload: dict[str, Any],
        external_id: str,
        options: list[Any],
        variants: list[Any],
        price: Decimal | None,
        compare_at_price: Decimal | None,
    ) -> dict[str, Any]:
        raw_data: dict[str, Any] = {
            "link": url,
            "currency": DEFAULT_CURRENCY,
            "product_id": external_id,
            "options": _options(options),
            "variants": _variants(variants),
        }

        handle = _as_str(payload.get("handle"))
        if handle is not None:
            raw_data["handle"] = handle
        vendor = _as_str(payload.get("vendor"))
        if vendor is not None:
            raw_data["vendor"] = vendor
        product_type = _as_str(payload.get("type"))
        if product_type is not None:
            raw_data["product_type"] = product_type
        if price is not None:
            raw_data["price"] = float(price)
        if compare_at_price is not None:
            raw_data["compare_at_price"] = float(compare_at_price)

        return raw_data


def _product_json_url(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if not path.endswith(".js"):
        path = f"{path}.js"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def _availability(
    payload: dict[str, Any],
    variants: list[Any],
) -> ProductAvailability | None:
    available = payload.get("available")
    if isinstance(available, bool):
        return "in_stock" if available else "out_of_stock"

    variant_values = [
        variant.get("available")
        for variant in variants
        if isinstance(variant, dict) and isinstance(variant.get("available"), bool)
    ]
    if any(variant_values):
        return "in_stock"
    if variant_values:
        return "out_of_stock"
    return None


def _scraped_variants(
    options: list[Any],
    variants: list[Any],
) -> list[ScrapedVariant]:
    size_index: int | None = None
    color_index: int | None = None
    for index, option in enumerate(options):
        if not isinstance(option, dict):
            continue
        name = _as_str(option.get("name"))
        if name is None:
            continue
        if size_index is None and _is_size_option(name):
            size_index = index
        if color_index is None and _is_color_option(name):
            color_index = index
    if size_index is None:
        return []

    result: list[ScrapedVariant] = []
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        values = variant.get("options")
        size = None
        color = None
        if isinstance(values, list) and size_index < len(values):
            size = _as_str(values[size_index])
        if (
            color_index is not None
            and isinstance(values, list)
            and color_index < len(values)
        ):
            color = _as_str(values[color_index])
        if size is None:
            size = _as_str(variant.get("title"))
        if size is None:
            continue

        available = variant.get("available")
        if available is True:
            availability: ProductAvailability | None = "in_stock"
        elif available is False:
            availability = "out_of_stock"
        else:
            availability = None

        result.append(
            ScrapedVariant(
                size=normalize_size(size, system="EU") or size,
                color=color,
                price=_price_from_cents(variant.get("price")),
                currency=DEFAULT_CURRENCY,
                availability=availability,
                list_price=_positive_price(variant.get("compare_at_price")),
            )
        )
    return result


def _sizes(options: list[Any]) -> list[str]:
    sizes: list[str] = []
    for option in options:
        if not isinstance(option, dict):
            continue
        name = _as_str(option.get("name"))
        if name is None or not _is_size_option(name):
            continue
        values = option.get("values")
        if not isinstance(values, list):
            continue
        for value in values:
            size = _as_str(value)
            if size is not None:
                sizes.append(size)
    return normalize_sizes(sizes, system="EU")


def _is_size_option(name: str) -> bool:
    normalized = name.casefold()
    return any(token in normalized for token in ("koko", "size", "pituus", "length"))


def _is_color_option(name: str) -> bool:
    normalized = name.casefold()
    return any(token in normalized for token in ("väri", "vari", "color", "colour"))


def _options(options: list[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for option in options:
        if not isinstance(option, dict):
            continue
        entry: dict[str, Any] = {}
        name = _as_str(option.get("name"))
        if name is not None:
            entry["name"] = name
        values = option.get("values")
        if isinstance(values, list):
            cleaned = [value for value in (_as_str(item) for item in values) if value]
            if cleaned:
                entry["values"] = cleaned
        if entry:
            result.append(entry)
    return result


def _variants(variants: list[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for variant in variants:
        if not isinstance(variant, dict):
            continue

        entry: dict[str, Any] = {}
        variant_id = _as_str(variant.get("id"))
        if variant_id is not None:
            entry["variant_id"] = variant_id
        title = _as_str(variant.get("title"))
        if title is not None:
            entry["title"] = title
        sku = _as_str(variant.get("sku"))
        if sku is not None:
            entry["sku"] = sku
        barcode = _as_str(variant.get("barcode"))
        if barcode is not None:
            entry["barcode"] = barcode

        values = variant.get("options")
        if isinstance(values, list):
            cleaned = [value for value in (_as_str(item) for item in values) if value]
            if cleaned:
                entry["options"] = cleaned

        price = _price_from_cents(variant.get("price"))
        if price is not None:
            entry["price"] = float(price)
        compare_at_price = _positive_price(variant.get("compare_at_price"))
        if compare_at_price is not None:
            entry["compare_at_price"] = float(compare_at_price)

        available = variant.get("available")
        if isinstance(available, bool):
            entry["available"] = available

        result.append(entry)
    return result


def _min_variant_price(variants: list[Any]) -> Decimal | None:
    prices = [
        price
        for variant in variants
        if isinstance(variant, dict)
        for price in [_price_from_cents(variant.get("price"))]
        if price is not None
    ]
    return min(prices) if prices else None


def _price_from_cents(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        cents = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not cents.is_finite():
        return None
    return (cents / Decimal(100)).quantize(Decimal("0.01"))


def _positive_price(value: Any) -> Decimal | None:
    price = _price_from_cents(value)
    if price is None or price <= 0:
        return None
    return price


def _normalize_image_url(value: Any) -> str | None:
    text = _as_str(value)
    if text is None:
        return None
    if text.startswith("//"):
        return f"https:{text}"
    return text


def _first_image(value: Any) -> str | None:
    if not isinstance(value, list):
        return _normalize_image_url(value)
    for item in value:
        image = _normalize_image_url(item)
        if image is not None:
            return image
    return None


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
