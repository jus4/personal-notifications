import json
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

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
from app.services.sizes import normalize_sizes

logger = logging.getLogger(__name__)

DEFAULT_CURRENCY = "EUR"
PRODUCT_ID_RE = re.compile(r"/p(\d+)")
IN_STOCK_VALUES = frozenset(
    {"instock", "onlineonly", "instoreonly", "limitedavailability"}
)
OUT_OF_STOCK_VALUES = frozenset({"outofstock", "soldout", "discontinued"})
AVAILABILITY_ENDPOINT = "/ajax/vapaana.php"
UNAVAILABLE_RE = re.compile(
    r"ominaisuusvapaana__(\d+)_tile\"\)\.toggleClass\("
    r"'property_value_unavailable', true\)"
)


@dataclass(slots=True)
class PropertyOption:
    key: str
    label: str
    price_delta: Decimal | None = None


@dataclass(slots=True)
class ProductProperty:
    name: str
    kind: str
    options: list[PropertyOption] = field(default_factory=list)
    selected_key: str | None = None


@register_product_adapter
class VarusteProductAdapter(ProductSourceAdapter):
    key = "varuste_html"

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

        product: ScrapedProduct | None = None
        async with text_session(profile) as session:
            html = await fetch_text(target, session=session, profile=profile)
            product = self.parse(html, target)
            if product is not None:
                await _apply_variant_availability(
                    product,
                    session=session,
                    profile=profile,
                    referer=target,
                )

        if product is None:
            raise ValueError(
                f"Could not find product data for {target!r} (source {source.slug!r})"
            )
        return [product]

    @classmethod
    def parse(cls, html: str, url: str) -> ScrapedProduct | None:
        soup = BeautifulSoup(html, "html.parser")
        external_id = _external_id(soup, url)
        title = _text(soup.select_one('h1[itemprop="name"]'))
        if not external_id or not title:
            logger.warning("Could not extract product identity from %s", url)
            return None

        price = _price(soup)
        currency = _currency(soup)
        if currency is None and price is not None:
            currency = DEFAULT_CURRENCY
        availability = _availability(soup)

        properties = _properties(soup)
        color_property = next(
            (item for item in properties if item.kind == "color"),
            None,
        )
        size_property = next(
            (item for item in properties if item.kind == "size"),
            None,
        )

        sizes = (
            normalize_sizes([option.label for option in size_property.options])
            if size_property is not None
            else []
        )
        scraped_variants, raw_variants = _build_variants(
            size_property,
            color_property,
            base_price=price,
            currency=currency,
            availability=availability,
        )
        price, price_max = summarize_variants(
            scraped_variants,
            fallback_price=price,
        )

        color, color_id = _default_color(color_property)
        return ScrapedProduct(
            external_id=external_id,
            title=title,
            url=url,
            price=price,
            price_max=price_max,
            currency=currency,
            availability=availability,
            image_url=_image(soup, url),
            sizes=sizes,
            variants=scraped_variants,
            raw_data=cls._raw_data(
                url=url,
                soup=soup,
                external_id=external_id,
                price=price,
                currency=currency,
                color=color,
                color_id=color_id,
                variants=raw_variants,
            ),
        )

    @staticmethod
    def _raw_data(
        *,
        url: str,
        soup: BeautifulSoup,
        external_id: str,
        price: Decimal | None,
        currency: str | None,
        color: str | None,
        color_id: str | None,
        variants: list[dict[str, Any]],
    ) -> dict[str, Any]:
        raw_data: dict[str, Any] = {
            "link": url,
            "currency": currency or DEFAULT_CURRENCY,
            "product_id": external_id,
            "variants": variants,
        }

        brand = _text(soup.select_one('[itemprop="brand"]'))
        if brand is not None:
            raw_data["brand"] = brand
        if color is not None:
            raw_data["color"] = color
        if color_id is not None:
            raw_data["color_id"] = color_id
        if price is not None:
            raw_data["price"] = float(price)

        return raw_data


def _properties(soup: BeautifulSoup) -> list[ProductProperty]:
    form = soup.find("form", id="lomake")
    if form is None:
        return []

    result: list[ProductProperty] = []
    for selection in form.find_all(
        "div",
        class_="property_selection",
        recursive=False,
    ):
        name = _text(selection.select_one(".property_type_name")) or ""
        kind = _property_kind(name)
        options = _property_options(selection)
        if not options:
            continue
        selected_key = _selected_option_key(selection, options)
        result.append(
            ProductProperty(
                name=name,
                kind=kind,
                options=options,
                selected_key=selected_key,
            )
        )
    return result


def _property_kind(name: str) -> str:
    normalized = name.casefold()
    if any(token in normalized for token in ("väri", "vari", "color", "colour")):
        return "color"
    if any(token in normalized for token in ("koko", "size", "pituus", "length")):
        return "size"
    return "other"


def _property_options(selection: Any) -> list[PropertyOption]:
    options: list[PropertyOption] = []
    seen: set[str] = set()
    for item in selection.select("[data-option-key], [data-value]"):
        key = _as_str(item.get("data-option-key")) or _as_str(item.get("data-value"))
        if key is None or key == "-" or key in seen:
            continue
        seen.add(key)
        options.append(
            PropertyOption(
                key=key,
                label=_option_label(item, key),
                price_delta=_option_price_delta(item, key),
            )
        )
    return options


def _selected_option_key(
    selection: Any,
    options: list[PropertyOption],
) -> str | None:
    selected = selection.select_one(".selected[data-option-key], .selected[data-value]")
    if selected is not None:
        key = _as_str(selected.get("data-option-key")) or _as_str(
            selected.get("data-value")
        )
        if key is not None and key != "-":
            return key

    hidden = selection.select_one('input[type="hidden"][name="_omin[]"]')
    if hidden is not None:
        key = _as_str(hidden.get("value"))
        if key is not None and any(option.key == key for option in options):
            return key
    return options[0].key if options else None


def _option_label(item: Any, fallback: str) -> str:
    label = item.select_one('div[id^="property_name"]')
    if label is not None:
        parts = [
            str(child)
            for child in label.contents
            if getattr(child, "name", None) != "small"
        ]
        text = BeautifulSoup("".join(parts), "html.parser").get_text(
            " ",
            strip=True,
        )
        if text:
            return " ".join(text.split())
    return _text(item) or fallback


def _option_price_delta(item: Any, key: str) -> Decimal | None:
    price_info = item.select_one(f"small.property_price_info_{key}")
    if price_info is None:
        price_info = item.select_one("small[class^='property_price_info_']")
    if price_info is None:
        return None
    return _parse_price_delta(_text(price_info))


def _parse_price_delta(value: str | None) -> Decimal | None:
    if value is None:
        return None
    match = re.search(r"[+-]?\s*\d+(?:[.,]\d+)?", value)
    if match is None:
        return None
    return _to_decimal(match.group(0).replace(" ", ""))


def _build_variants(
    size_property: ProductProperty | None,
    color_property: ProductProperty | None,
    *,
    base_price: Decimal | None,
    currency: str | None,
    availability: ProductAvailability | None,
) -> tuple[list[ScrapedVariant], list[dict[str, Any]]]:
    if size_property is None or not size_property.options:
        return [], []

    colors: list[PropertyOption | None] = (
        list(color_property.options)
        if color_property is not None and color_property.options
        else [None]
    )
    variants: list[ScrapedVariant] = []
    raw_variants: list[dict[str, Any]] = []
    for color in colors:
        for size in size_property.options:
            variant_price = _variant_price(base_price, size, color)
            variants.append(
                ScrapedVariant(
                    size=size.label,
                    color=color.label if color is not None else None,
                    price=variant_price,
                    currency=currency,
                    availability=availability,
                )
            )
            entry: dict[str, Any] = {
                "size": size.label,
                "property_value_id": size.key,
                "size_option_key": size.key,
            }
            if color is not None:
                entry["color"] = color.label
                entry["color_id"] = color.key
                entry["color_option_key"] = color.key
            if variant_price is not None:
                entry["price"] = float(variant_price)
            if size.price_delta is not None:
                entry["price_delta"] = float(size.price_delta)
            if color is not None and color.price_delta is not None:
                entry["color_price_delta"] = float(color.price_delta)
            if availability is not None:
                entry["availability"] = availability
            raw_variants.append(entry)
    return variants, raw_variants


def _variant_price(
    base_price: Decimal | None,
    size: PropertyOption,
    color: PropertyOption | None,
) -> Decimal | None:
    if base_price is None:
        return None
    price = base_price
    if size.price_delta is not None:
        price += size.price_delta
    if color is not None and color.price_delta is not None:
        price += color.price_delta
    return price


def _default_color(
    color_property: ProductProperty | None,
) -> tuple[str | None, str | None]:
    if color_property is None or not color_property.options:
        return None, None
    selected = next(
        (
            option
            for option in color_property.options
            if option.key == color_property.selected_key
        ),
        color_property.options[0],
    )
    return selected.label, selected.key


async def _apply_variant_availability(
    product: ScrapedProduct,
    *,
    session: Any,
    profile: Any,
    referer: str,
) -> None:
    raw_data = product.raw_data or {}
    raw_variants = raw_data.get("variants")
    if (
        not isinstance(raw_variants, list)
        or not product.variants
        or len(raw_variants) != len(product.variants)
        or not product.external_id.isdigit()
    ):
        return

    size_keys = list(
        dict.fromkeys(
            str(entry["size_option_key"])
            for entry in raw_variants
            if isinstance(entry, dict) and entry.get("size_option_key")
        )
    )
    if not size_keys:
        return

    availability_by_size: dict[str, tuple[bool, set[str]]] = {}
    for size_key in size_keys:
        details = await _fetch_size_availability(
            product.external_id,
            size_key,
            session=session,
            profile=profile,
            referer=referer,
        )
        if details is not None:
            availability_by_size[size_key] = details

    if not availability_by_size:
        return

    for entry, variant in zip(raw_variants, product.variants, strict=True):
        if not isinstance(entry, dict):
            continue
        size_key = str(entry.get("size_option_key") or "")
        details = availability_by_size.get(size_key)
        if details is None:
            continue
        size_unavailable, unavailable_keys = details
        color_key = _as_str(entry.get("color_option_key"))
        if size_unavailable or (
            color_key is not None and color_key in unavailable_keys
        ):
            variant.availability = "out_of_stock"
            entry["availability"] = "out_of_stock"
        else:
            variant.availability = "in_stock"
            entry["availability"] = "in_stock"

    statuses = [
        variant.availability
        for variant in product.variants
        if variant.availability is not None
    ]
    if statuses:
        if "in_stock" in statuses:
            product.availability = "in_stock"
        elif all(status == "out_of_stock" for status in statuses):
            product.availability = "out_of_stock"
        else:
            product.availability = "unknown"
    product.price, product.price_max = summarize_variants(product.variants)
    raw_data["variants"] = raw_variants
    product.raw_data = raw_data


async def _fetch_size_availability(
    product_id: str,
    size_key: str,
    *,
    session: Any,
    profile: Any,
    referer: str,
) -> tuple[bool, set[str]] | None:
    endpoint = urljoin(referer, AVAILABILITY_ENDPOINT)
    params = [
        ("_lyhyt", "1"),
        ("products[0][_id]", product_id),
        ("products[0][_kpl]", "1"),
        ("products[0][_omin][]", size_key),
    ]
    url = f"{endpoint}?{urlencode(params)}"
    try:
        text = await fetch_text(
            url,
            session=session,
            profile=profile,
            headers={
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": referer,
            },
        )
        payload = json.loads(text)
    except Exception:
        logger.warning(
            "Could not load Varuste availability for product %s size option %s",
            product_id,
            size_key,
            exc_info=True,
        )
        return None

    if not isinstance(payload, dict):
        return None
    product_info = payload.get(product_id)
    if not isinstance(product_info, dict):
        return None
    script = product_info.get("script")
    if not isinstance(script, str) or not script:
        return None
    unavailable = set(UNAVAILABLE_RE.findall(script))
    return size_key in unavailable, unavailable


def _external_id(soup: BeautifulSoup, url: str) -> str | None:
    product_id = soup.select_one('input[name="_tuoteid"]')
    if product_id is not None:
        value = _as_str(product_id.get("value"))
        if value is not None:
            return value

    match = PRODUCT_ID_RE.search(urlsplit(url).path)
    return match.group(1) if match is not None else None


def _price(soup: BeautifulSoup) -> Decimal | None:
    meta = soup.select_one('meta[itemprop="price"]')
    if meta is not None:
        price = _to_decimal(meta.get("content"))
        if price is not None:
            return price
    return _to_decimal(_text(soup.select_one("#price_text")))


def _currency(soup: BeautifulSoup) -> str | None:
    meta = soup.select_one('meta[itemprop="priceCurrency"]')
    if meta is None:
        return None
    currency = _as_str(meta.get("content"))
    return currency.upper() if currency is not None else None


def _availability(soup: BeautifulSoup) -> ProductAvailability | None:
    link = soup.select_one('link[itemprop="availability"]')
    if link is not None:
        status = _normalize_availability(link.get("href"))
        if status is not None:
            return status

    form = soup.find("form", id="lomake")
    if form is not None and form.select_one(".varastossa") is not None:
        return "in_stock"
    return None


def _normalize_availability(value: Any) -> ProductAvailability | None:
    text = _as_str(value)
    if text is None:
        return None
    token = text.rsplit("/", 1)[-1].casefold()
    if token in IN_STOCK_VALUES:
        return "in_stock"
    if token in OUT_OF_STOCK_VALUES:
        return "out_of_stock"
    return "unknown"


def _image(soup: BeautifulSoup, url: str) -> str | None:
    image = soup.select_one('img[itemprop="image"]')
    if image is None:
        return None
    value = _as_str(image.get("src")) or _as_str(image.get("data-src"))
    return urljoin(url, value) if value is not None else None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    text = str(value).strip().replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        result = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _text(element: Any) -> str | None:
    if element is None:
        return None
    text = element.get_text(" ", strip=True)
    return text or None


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
