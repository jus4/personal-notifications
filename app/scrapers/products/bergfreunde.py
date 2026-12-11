import json
import logging
import re
from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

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
from app.scrapers.http import fetch_text, text_session, validate_url
from app.scrapers.registry import register_product_adapter
from app.services.sizes import SizeSystem, normalize_size, normalize_sizes

logger = logging.getLogger(__name__)

ARTICLE_RE = re.compile(r"window\.oBfArticle\['[^']+'\]\s*=\s*(\{.*?\});", re.DOTALL)
DEFAULT_CURRENCY = "EUR"
DOM_SIZE_SELECTOR = "#js-varlist-size"
DOM_UNAVAILABLE_CLASS = "js-currently-not-available"
OUT_OF_STOCK_VALUES = frozenset({"outofstock", "soldout", "discontinued"})
BARE_NUMBER_RE = re.compile(r"^\d+(?:[.,]\d+)?$")


@register_product_adapter
class BergfreundeProductAdapter(ProductSourceAdapter):
    key = "bergfreunde_html"

    async def fetch(self, source: Source, url: str) -> list[ScrapedProduct]:
        target = url or source.url
        if not target:
            raise ValueError(f"Source {source.slug!r} has no URL configured")

        validate_url(target)
        profile = resolve_http_profile(
            source,
            get_settings(),
            html=True,
            allow_default_proxy=False,
        )

        async with text_session(profile) as session:
            html = await fetch_text(target, session=session, profile=profile)

        product = self.parse(html, target)
        if product is None:
            raise ValueError(
                f"Could not find product data for {target!r} (source {source.slug!r})"
            )
        return [product]

    @classmethod
    def parse(cls, html: str, url: str) -> ScrapedProduct | None:
        soup = BeautifulSoup(html, "html.parser")
        product_json = cls._product_json_ld(soup)
        product_group = cls._product_group_json_ld(soup)
        article = cls._article_data(html)
        main = article.get("main")
        if not isinstance(main, dict):
            main = {}
        variants = article.get("variants")
        if not isinstance(variants, dict):
            variants = {}

        details = soup.select_one("#details[data-sku]")
        external_id = (
            _as_str(product_json.get("sku"))
            or _as_str(details.get("data-sku") if details is not None else None)
            or _slug_from_url(url)
        )
        title = _as_str(product_json.get("name")) or _page_title(soup)
        if not external_id or not title:
            logger.warning("Could not extract product identity from %s", url)
            return None

        stock = main.get("stockStatus")
        main_price = _to_decimal(main.get("price"))
        list_price = _to_decimal(main.get("tprice"))
        image_url = (
            _first_image(product_json.get("image"))
            or _as_str(main.get("largeimage"))
            or _as_str(main.get("detailimage"))
        )
        scraped_variants = _scraped_variants(variants, product_group=product_group)
        price, price_max = summarize_variants(
            scraped_variants,
            fallback_price=main_price,
        )
        raw_data = cls._raw_data(
            url=url,
            main=main,
            stock=stock,
            variants=variants,
            product_json=product_json,
            price=price,
            list_price=list_price,
        )

        return ScrapedProduct(
            external_id=external_id,
            title=title,
            url=url,
            price=price,
            price_max=price_max,
            currency=DEFAULT_CURRENCY if price is not None else None,
            availability=_availability(stock),
            image_url=image_url,
            sizes=_sizes(soup, variants, product_group),
            variants=scraped_variants,
            raw_data=raw_data,
        )

    @classmethod
    def _raw_data(
        cls,
        *,
        url: str,
        main: dict[str, Any],
        stock: Any,
        variants: dict[str, Any],
        product_json: dict[str, Any],
        price: Decimal | None,
        list_price: Decimal | None,
    ) -> dict[str, Any]:
        raw_data: dict[str, Any] = {
            "link": url,
            "currency": DEFAULT_CURRENCY,
            "variants": _variants(variants),
        }

        if price is not None:
            raw_data["price"] = float(price)
        if list_price is not None:
            raw_data["list_price"] = float(list_price)

        formatted_price = _as_str(main.get("priceFormatted"))
        if formatted_price is not None:
            raw_data["price_formatted"] = formatted_price
        formatted_list_price = _as_str(main.get("tpriceFormatted"))
        if formatted_list_price is not None:
            raw_data["list_price_formatted"] = formatted_list_price

        discount = _as_int(main.get("percent"))
        if discount is not None:
            raw_data["discount_percent"] = discount

        if isinstance(stock, dict):
            stock_text = _as_str(stock.get("text"))
            if stock_text is not None:
                raw_data["stock_text"] = stock_text
            stock_quantity = _as_int(stock.get("oxStock"))
            if stock_quantity is not None:
                raw_data["stock_quantity"] = stock_quantity

        rating = product_json.get("aggregateRating")
        if isinstance(rating, dict):
            rating_data = {}
            rating_value = _as_str(rating.get("ratingValue"))
            rating_count = _as_str(rating.get("ratingCount"))
            if rating_value is not None:
                rating_data["value"] = rating_value
            if rating_count is not None:
                rating_data["count"] = rating_count
            if rating_data:
                raw_data["rating"] = rating_data

        return raw_data

    @classmethod
    def _product_json_ld(cls, soup: BeautifulSoup) -> dict[str, Any]:
        for payload in cls._json_ld_payloads(soup):
            if cls._is_product(payload):
                return payload
        return {}

    @classmethod
    def _product_group_json_ld(cls, soup: BeautifulSoup) -> dict[str, Any]:
        for payload in cls._json_ld_payloads(soup):
            if cls._has_type(payload, "ProductGroup"):
                return payload
        return {}

    @staticmethod
    def _json_ld_payloads(soup: BeautifulSoup) -> Iterator[Any]:
        for script in soup.select('script[type="application/ld+json"]'):
            raw = script.string if script.string is not None else script.get_text()
            raw = raw.strip()
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("Skipping malformed JSON-LD block")
                continue
            if isinstance(payload, list):
                yield from payload
            else:
                yield payload

    @staticmethod
    def _is_product(payload: Any) -> bool:
        return BergfreundeProductAdapter._has_type(payload, "Product")

    @staticmethod
    def _has_type(payload: Any, expected: str) -> bool:
        if not isinstance(payload, dict):
            return False
        types = payload.get("@type")
        if isinstance(types, str):
            return types == expected
        if isinstance(types, list):
            return expected in types
        return False

    @staticmethod
    def _article_data(html: str) -> dict[str, Any]:
        match = ARTICLE_RE.search(html)
        if match is None:
            return {}
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            logger.warning("Skipping malformed window.oBfArticle payload")
            return {}
        return payload if isinstance(payload, dict) else {}


def _sizes(
    soup: BeautifulSoup,
    variants: dict[str, Any],
    product_group: dict[str, Any],
) -> list[str]:
    dom_available, dom_unavailable = _dom_size_info(soup)

    specs = _size_specs(product_group)
    if specs:
        sizes = [
            size
            for name, system, unavailable in specs
            if not unavailable
            for size in [normalize_size(name, system=system)]
            if size is not None
        ]
        return _without_dom_unavailable(
            normalize_sizes(sizes, system="EU"),
            dom_unavailable,
        )

    variant_entries = _variant_size_entries(variants)
    if variant_entries:
        sizes = [size for size, unavailable in variant_entries if not unavailable]
        return _without_dom_unavailable(
            normalize_sizes(sizes, system="EU"),
            dom_unavailable,
        )

    return dom_available


def _size_specs(
    product_group: dict[str, Any],
) -> list[tuple[str, SizeSystem, bool]]:
    variants = product_group.get("hasVariant")
    if isinstance(variants, dict):
        variants = [variants]
    if not isinstance(variants, list):
        return []

    specs: list[tuple[str, SizeSystem, bool]] = []
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        size = variant.get("size")
        if isinstance(size, dict):
            name = _as_str(size.get("name"))
            system = _size_system(size.get("sizeSystem"))
        else:
            name = _as_str(size)
            system = "EU"
        if name is not None:
            specs.append((name, system, _offers_out_of_stock(variant)))
    return specs


def _variant_size_entries(
    variants: dict[str, Any],
) -> list[tuple[str, bool]]:
    entries: list[tuple[str, bool]] = []
    for variant in variants.values():
        if not isinstance(variant, dict):
            continue
        attributes = variant.get("variants")
        if not isinstance(attributes, dict):
            continue
        size = _as_str(attributes.get("size"))
        if size is None:
            continue
        unavailable = _availability(variant.get("stockStatus")) == "out_of_stock"
        entries.append((size, unavailable))
    return entries


def _offers_out_of_stock(variant: dict[str, Any]) -> bool:
    offers = variant.get("offers")
    if isinstance(offers, dict):
        offers = [offers]
    if not isinstance(offers, list):
        return False

    statuses = [
        token
        for offer in offers
        if isinstance(offer, dict)
        for token in [_availability_token(offer.get("availability"))]
        if token is not None
    ]
    return bool(statuses) and all(status in OUT_OF_STOCK_VALUES for status in statuses)


def _availability_token(value: Any) -> str | None:
    text = _as_str(value)
    if text is None:
        return None
    return text.rsplit("/", 1)[-1].casefold()


def _dom_size_info(soup: BeautifulSoup) -> tuple[list[str], set[str]]:
    """Return DOM sizes: (available, explicitly unavailable)."""
    container = soup.select_one(DOM_SIZE_SELECTOR)
    if container is None:
        return [], set()

    system = _dom_size_system(container)
    entries = _dom_size_entries(container)
    all_sizes = normalize_sizes(
        (size for size, _ in entries),
        system=system,
    )
    unavailable = {
        normalized
        for size, is_unavailable in entries
        if is_unavailable
        for normalized in [normalize_size(size, system=system)]
        if normalized is not None
    }
    available = [size for size in all_sizes if size not in unavailable]
    return available, unavailable


def _dom_size_entries(container: Any) -> list[tuple[str, bool]]:
    entries: list[tuple[str, bool]] = []
    for item in container.select("li[data-varsel]"):
        size = _as_str(item.get("data-varsel"))
        if size is None:
            anchor = item.select_one("a[data-variant]")
            size = _as_str(anchor.get("data-variant") if anchor is not None else None)
        if size is None:
            continue
        entries.append((size, _dom_size_unavailable(item, container)))

    if entries:
        return entries

    for anchor in container.select("a[data-variant]"):
        size = _as_str(anchor.get("data-variant"))
        if size is not None:
            entries.append((size, _dom_size_unavailable(anchor, container)))
    return entries


def _dom_size_unavailable(element: Any, container: Any) -> bool:
    node = element
    while node is not None:
        if _is_unavailable_marker(node):
            return True
        if node is container:
            break
        node = node.parent

    marker = element.select_one(f".{DOM_UNAVAILABLE_CLASS}")
    return marker is not None


def _is_unavailable_marker(node: Any) -> bool:
    if not hasattr(node, "get"):
        return False
    classes = node.get("class") or []
    if isinstance(classes, str):
        classes = classes.split()
    if DOM_UNAVAILABLE_CLASS in classes:
        return True
    if node.get("aria-disabled") in {"true", "True"}:
        return True
    return bool(node.has_attr("disabled"))


def _dom_size_system(container: Any) -> SizeSystem:
    spec = container.select_one(".size-spec")
    if spec is None:
        return "EU"
    return _size_system(spec.get_text(" ", strip=True))


def _without_dom_unavailable(
    sizes: list[str],
    unavailable: set[str],
) -> list[str]:
    if not unavailable:
        return sizes
    return [size for size in sizes if size not in unavailable]


def _size_system(value: Any) -> SizeSystem:
    text = _as_str(value)
    if text is None:
        return "EU"
    normalized = text.casefold()
    if "uk" in normalized:
        return "UK"
    if "us" in normalized:
        return "US"
    return "EU"


def _scraped_variants(
    variants: dict[str, Any],
    *,
    product_group: dict[str, Any],
) -> list[ScrapedVariant]:
    entries = _variants(variants)
    systems = {name: system for name, system, _ in _size_specs(product_group)}
    default_system = _variant_size_system(entries)
    result: list[ScrapedVariant] = []
    for entry in entries:
        size = _as_str(entry.get("size"))
        if size is None:
            continue
        system = systems.get(size, default_system)
        result.append(
            ScrapedVariant(
                size=normalize_size(size, system=system) or size,
                color=_as_str(entry.get("color")),
                price=_to_decimal(entry.get("price")),
                currency=DEFAULT_CURRENCY,
                availability=entry.get("availability"),
                list_price=_to_decimal(entry.get("list_price")),
            )
        )
    return result


def _variant_size_system(entries: list[dict[str, Any]]) -> SizeSystem:
    numbers: list[float] = []
    for entry in entries:
        size = _as_str(entry.get("size"))
        if size is None:
            continue
        text = size.strip()
        if not BARE_NUMBER_RE.fullmatch(text):
            continue
        try:
            numbers.append(float(text.replace(",", ".")))
        except ValueError:
            continue
    # Bergfreunde stores Five Ten men's shoes in UK sizes without a prefix.
    if numbers and max(numbers) <= 20:
        return "UK"
    return "EU"


def _variants(variants: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for variant in variants.values():
        if not isinstance(variant, dict):
            continue

        stock = variant.get("stockStatus")
        attributes = variant.get("variants")
        if not isinstance(attributes, dict):
            attributes = {}

        entry: dict[str, Any] = {}
        variant_id = _as_str(variant.get("oxid"))
        if variant_id is not None:
            entry["variant_id"] = variant_id
        ean = _as_str(variant.get("ean"))
        if ean is not None:
            entry["ean"] = ean
        color = _as_str(attributes.get("color"))
        if color is not None:
            entry["color"] = color
        size = _as_str(attributes.get("size"))
        if size is not None:
            entry["size"] = size

        price = _to_decimal(variant.get("price"))
        if price is not None:
            entry["price"] = float(price)
        list_price = _to_decimal(variant.get("tprice"))
        if list_price is not None:
            entry["list_price"] = float(list_price)
        price_formatted = _as_str(variant.get("priceFormatted"))
        if price_formatted is not None:
            entry["price_formatted"] = price_formatted
        list_price_formatted = _as_str(variant.get("tpriceFormatted"))
        if list_price_formatted is not None:
            entry["list_price_formatted"] = list_price_formatted

        availability = _availability(stock)
        if availability is not None:
            entry["availability"] = availability

        if isinstance(stock, dict):
            stock_text = _as_str(stock.get("text"))
            if stock_text is not None:
                entry["stock_text"] = stock_text
            stock_quantity = _as_int(stock.get("oxStock"))
            if stock_quantity is not None:
                entry["stock_quantity"] = stock_quantity

        result.append(entry)
    return result


def _availability(stock: Any) -> ProductAvailability | None:
    if not isinstance(stock, dict):
        return None
    buyable = stock.get("isBuyable")
    if isinstance(buyable, bool):
        return "in_stock" if buyable else "out_of_stock"
    if isinstance(buyable, int):
        return "in_stock" if buyable else "out_of_stock"
    return "unknown"


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _first_image(value: Any) -> str | None:
    if isinstance(value, list):
        for item in value:
            image = _as_str(item)
            if image is not None:
                return image
        return None
    return _as_str(value)


def _page_title(soup: BeautifulSoup) -> str | None:
    heading = soup.select_one("h1")
    if heading is not None:
        title = heading.get_text(" ", strip=True)
        if title:
            return title
    meta = soup.select_one('meta[property="og:title"]')
    if meta is not None:
        return _as_str(meta.get("content"))
    return None


def _slug_from_url(url: str) -> str | None:
    path = urlsplit(url).path.rstrip("/")
    if not path:
        return None
    slug = path.rsplit("/", 1)[-1]
    return slug or None
