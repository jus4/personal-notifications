import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import case, exists, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, or_, select

from app.models.category import Category
from app.models.common import utcnow
from app.models.manufacturer import Manufacturer
from app.models.product import Product
from app.models.product_attribute import ProductAttribute
from app.models.product_source import ProductSource
from app.models.product_variant import ProductSourceVariant
from app.models.source import Source
from app.scrapers.base import ScrapedProduct, variant_records
from app.scrapers.http import validate_url
from app.services.sizes import normalize_sizes, size_sort_key
from app.services.variant_index import sync_offer, sync_product_attributes
from app.services.variant_values import variant_sort_key


@dataclass(slots=True)
class MatchedVariant:
    kind: str
    value: str
    unit: str | None
    price_min: Decimal | None
    currency: str | None
    source_slug: str | None
    url: str | None


@dataclass(slots=True)
class ProductCard:
    product: Product
    source_count: int
    price_min: Decimal | None
    price_max: Decimal | None
    currency: str | None
    last_scraped_at: datetime | None
    image_url: str | None
    manufacturer: Manufacturer | None
    category: Category | None
    matched: MatchedVariant | None = None
    available_lengths: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ProductPage:
    products: list[ProductCard]
    total: int
    page: int
    pages: int
    per_page: int

    @property
    def has_previous(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def previous_page(self) -> int | None:
        return self.page - 1 if self.has_previous else None

    @property
    def next_page(self) -> int | None:
        return self.page + 1 if self.has_next else None


@dataclass(slots=True)
class ProductFilterValue:
    value: str
    count: int


@dataclass(slots=True)
class ProductFilterFacet:
    unit: str | None
    values: list[ProductFilterValue]


@dataclass(slots=True)
class ManufacturerFacet:
    slug: str
    name: str
    count: int


@dataclass(slots=True)
class ProductFilters:
    length: ProductFilterFacet | None
    manufacturer: list[ManufacturerFacet]


@dataclass(slots=True)
class ProductSourceView:
    link: ProductSource
    source: Source
    sizes: list[str]


@dataclass(slots=True)
class ProductSourceRow:
    link: ProductSource
    source: Source
    product: Product


@dataclass(slots=True)
class ProductSizePrice:
    size: str
    price: Decimal
    currency: str | None
    source_slug: str


@dataclass(slots=True)
class ProductDetail:
    product: Product
    sources: list[ProductSourceView]
    sizes: list[str]
    price_min: Decimal | None
    price_max: Decimal | None
    size_prices: list[ProductSizePrice]
    currency: str | None
    last_scraped_at: datetime | None
    image_url: str | None
    manufacturer: Manufacturer | None
    category: Category | None


class ProductRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_products(
        self,
        *,
        page: int = 1,
        per_page: int = 25,
        q: str | None = None,
        category_slug: str | None = None,
        manufacturer_slug: str | None = None,
        variant_filters: dict[str, list[str]] | None = None,
        in_stock: bool = False,
        sort: str | None = None,
    ) -> ProductPage:
        count_statement = (
            select(func.count(col(Product.id)))
            .outerjoin(
                Category,
                col(Product.category_id) == col(Category.id),
            )
            .outerjoin(
                Manufacturer,
                col(Product.manufacturer_id) == col(Manufacturer.id),
            )
        )
        available = _available_offer_condition()
        statement = (
            select(
                Product,
                func.count(col(ProductSource.id)),
                func.min(
                    case(
                        (available, col(ProductSource.price)),
                        else_=None,
                    )
                ),
                func.max(
                    case(
                        (
                            available,
                            func.coalesce(
                                col(ProductSource.price_max),
                                col(ProductSource.price),
                            ),
                        ),
                        else_=None,
                    )
                ),
                func.max(col(ProductSource.currency)),
                func.max(col(ProductSource.last_scraped_at)),
                func.max(col(ProductSource.image_url)),
                Manufacturer,
                Category,
            )
            .outerjoin(
                ProductSource,
                col(ProductSource.product_id) == col(Product.id),
            )
            .outerjoin(
                Manufacturer,
                col(Product.manufacturer_id) == col(Manufacturer.id),
            )
            .outerjoin(
                Category,
                col(Product.category_id) == col(Category.id),
            )
            .group_by(col(Product.id), col(Manufacturer.id), col(Category.id))
        )
        conditions = []
        if q:
            conditions.append(col(Product.title).ilike(f"%{q}%"))
        if category_slug:
            conditions.append(col(Category.slug) == category_slug)
        if manufacturer_slug:
            conditions.append(col(Manufacturer.slug) == manufacturer_slug)
        if in_stock:
            conditions.append(_in_stock_condition())

        filter_pairs: list[tuple[str, list[str]]] = []
        for kind, values in (variant_filters or {}).items():
            cleaned = [value for value in values if value]
            if not cleaned:
                continue
            filter_pairs.append((kind, cleaned))
            conditions.append(_attribute_filter_condition(kind, cleaned))

        for condition in conditions:
            count_statement = count_statement.where(condition)
            statement = statement.where(condition)

        order_clauses = []
        if sort in {"price", "-price"}:
            if filter_pairs:
                kind, values = filter_pairs[0]
                price_expression = func.coalesce(
                    _matched_price_expression(kind, values),
                    _attribute_price_expression(kind, values),
                )
            else:
                price_expression = _offer_price_expression()
            direction = (
                price_expression.asc() if sort == "price" else price_expression.desc()
            )
            order_clauses.append(direction.nulls_last())
            order_clauses.append(col(Product.id).asc())
        else:
            order_clauses.append(col(Product.updated_at).desc())
            order_clauses.append(col(Product.id).desc())
        statement = statement.order_by(*order_clauses)

        total = self.session.exec(count_statement).one()
        pages = (total + per_page - 1) // per_page if total else 0
        page = min(page, pages) if pages else 1

        rows = self.session.exec(
            statement.offset((page - 1) * per_page).limit(per_page)
        ).all()
        products = [
            ProductCard(
                product=row[0],
                source_count=row[1] or 0,
                price_min=row[2],
                price_max=row[3],
                currency=row[4],
                last_scraped_at=row[5],
                image_url=row[0].image_url or row[6],
                manufacturer=row[7],
                category=row[8],
            )
            for row in rows
        ]

        product_ids = [card.product.id for card in products if card.product.id]
        if product_ids:
            lengths = self._available_lengths(product_ids)
            matched: dict[int, MatchedVariant] = {}
            if filter_pairs:
                kind, values = filter_pairs[0]
                matched = self._matched_variants(product_ids, kind, values)
            for card in products:
                product_id = card.product.id or 0
                card.available_lengths = lengths.get(product_id, [])
                card.matched = matched.get(product_id)

        return ProductPage(
            products=products,
            total=total,
            page=page,
            pages=pages,
            per_page=per_page,
        )

    def _available_lengths(self, product_ids: list[int]) -> dict[int, list[str]]:
        rows = self.session.exec(
            select(ProductAttribute.product_id, ProductAttribute.value).where(
                col(ProductAttribute.product_id).in_(product_ids),
                col(ProductAttribute.kind) == "length",
            )
        ).all()
        grouped: dict[int, list[str]] = {}
        for product_id, value in rows:
            if not isinstance(value, str) or not value:
                continue
            values = grouped.setdefault(product_id, [])
            if value not in values:
                values.append(value)
        for values in grouped.values():
            values.sort(key=variant_sort_key)
        return grouped

    def _matched_variants(
        self,
        product_ids: list[int],
        kind: str,
        values: list[str],
    ) -> dict[int, MatchedVariant]:
        rows = self.session.exec(
            select(ProductSourceVariant, ProductSource, Source)
            .join(
                ProductSource,
                col(ProductSourceVariant.product_source_id) == col(ProductSource.id),
            )
            .join(Source, col(ProductSource.source_id) == col(Source.id))
            .where(
                col(ProductSource.product_id).in_(product_ids),
                col(ProductSourceVariant.kind) == kind,
                col(ProductSourceVariant.value).in_(values),
                col(ProductSourceVariant.price).is_not(None),
                _available_variant_condition(),
            )
            .order_by(
                col(ProductSourceVariant.price).asc(),
                col(ProductSourceVariant.id).asc(),
            )
        ).all()

        matched: dict[int, MatchedVariant] = {}
        for variant, link, source in rows:
            product_id = link.product_id
            if product_id in matched:
                continue
            matched[product_id] = MatchedVariant(
                kind=variant.kind,
                value=variant.value,
                unit=variant.unit or None,
                price_min=variant.price,
                currency=variant.currency or link.currency,
                source_slug=source.slug,
                url=link.url,
            )

        missing = [
            product_id for product_id in product_ids if product_id not in matched
        ]
        if not missing:
            return matched

        attributes = self.session.exec(
            select(ProductAttribute)
            .where(
                col(ProductAttribute.product_id).in_(missing),
                col(ProductAttribute.kind) == kind,
                col(ProductAttribute.value).in_(values),
                col(ProductAttribute.price_min).is_not(None),
            )
            .order_by(col(ProductAttribute.price_min).asc())
        ).all()
        if not attributes:
            return matched

        offers = self.session.exec(
            select(ProductSource, Source)
            .join(Source, col(ProductSource.source_id) == col(Source.id))
            .where(
                col(ProductSource.product_id).in_(missing),
                _available_offer_condition(),
            )
            .order_by(col(ProductSource.price).asc().nulls_last())
        ).all()
        offers_by_product: dict[int, list[tuple[ProductSource, Source]]] = {}
        for link, source in offers:
            offers_by_product.setdefault(link.product_id, []).append((link, source))

        for attribute in attributes:
            if attribute.product_id in matched:
                continue
            candidates = offers_by_product.get(attribute.product_id, [])
            chosen = next(
                (
                    (link, source)
                    for link, source in candidates
                    if source.slug == attribute.source_slug
                ),
                candidates[0] if candidates else None,
            )
            matched[attribute.product_id] = MatchedVariant(
                kind=attribute.kind,
                value=attribute.value,
                unit=attribute.unit or None,
                price_min=attribute.price_min,
                currency=chosen[0].currency if chosen is not None else None,
                source_slug=(
                    attribute.source_slug
                    if attribute.source_slug is not None
                    else chosen[1].slug
                    if chosen is not None
                    else None
                ),
                url=chosen[0].url if chosen is not None else None,
            )
        return matched

    def list_product_filters(
        self,
        *,
        category_slug: str | None = None,
        manufacturer_slug: str | None = None,
    ) -> ProductFilters:
        length_statement = (
            select(
                ProductAttribute.value,
                ProductAttribute.unit,
                func.count(func.distinct(col(ProductAttribute.product_id))),
            )
            .join(Product, col(ProductAttribute.product_id) == col(Product.id))
            .outerjoin(Category, col(Product.category_id) == col(Category.id))
            .outerjoin(
                Manufacturer,
                col(Product.manufacturer_id) == col(Manufacturer.id),
            )
            .where(col(ProductAttribute.kind) == "length")
            .group_by(ProductAttribute.value, ProductAttribute.unit)
        )
        if category_slug:
            length_statement = length_statement.where(
                col(Category.slug) == category_slug
            )
        if manufacturer_slug:
            length_statement = length_statement.where(
                col(Manufacturer.slug) == manufacturer_slug
            )
        length_rows = self.session.exec(length_statement).all()
        length_values = [
            ProductFilterValue(value=row[0], count=row[2] or 0)
            for row in length_rows
            if isinstance(row[0], str) and row[0]
        ]
        length_values.sort(key=lambda item: variant_sort_key(item.value))
        length_unit = next((row[1] for row in length_rows if row[1]), None)
        length = (
            ProductFilterFacet(unit=length_unit or "m", values=length_values)
            if length_rows
            else None
        )

        manufacturer_statement = (
            select(
                Manufacturer.slug,
                Manufacturer.name,
                func.count(func.distinct(col(Product.id))),
            )
            .join(Product, col(Product.manufacturer_id) == col(Manufacturer.id))
            .outerjoin(Category, col(Product.category_id) == col(Category.id))
            .group_by(Manufacturer.id, Manufacturer.slug, Manufacturer.name)
            .order_by(Manufacturer.name)
        )
        if category_slug:
            manufacturer_statement = manufacturer_statement.where(
                col(Category.slug) == category_slug
            )
        manufacturers = [
            ManufacturerFacet(slug=row[0], name=row[1], count=row[2] or 0)
            for row in self.session.exec(manufacturer_statement).all()
        ]

        return ProductFilters(length=length, manufacturer=manufacturers)

    def list_categories(self) -> list[tuple[Category, int]]:
        statement = (
            select(Category, func.count(col(Product.id)))
            .outerjoin(Product, col(Product.category_id) == col(Category.id))
            .group_by(
                col(Category.id),
                col(Category.name),
                col(Category.slug),
                col(Category.created_at),
                col(Category.updated_at),
            )
            .order_by(col(Category.name))
        )
        return [(row[0], row[1] or 0) for row in self.session.exec(statement).all()]

    def list_manufacturers(self) -> list[Manufacturer]:
        statement = select(Manufacturer).order_by(col(Manufacturer.name))
        return list(self.session.exec(statement).all())

    def list_all_categories(self) -> list[Category]:
        statement = select(Category).order_by(col(Category.name))
        return list(self.session.exec(statement).all())

    def update_product_classification(
        self,
        product_id: int,
        *,
        manufacturer_name: str | None,
        category_id: int | None,
    ) -> Product:
        product = self.session.get(Product, product_id)
        if product is None:
            raise ValueError("Product not found")

        cleaned_name = " ".join((manufacturer_name or "").split())
        manufacturer: Manufacturer | None = None
        if cleaned_name:
            manufacturer = self.session.exec(
                select(Manufacturer).where(
                    func.lower(col(Manufacturer.name)) == cleaned_name.lower()
                )
            ).first()
            if manufacturer is None:
                now = utcnow()
                manufacturer = Manufacturer(
                    name=cleaned_name,
                    slug=self._unique_manufacturer_slug(cleaned_name),
                    created_at=now,
                    updated_at=now,
                )
                self.session.add(manufacturer)
                self.session.flush()

        category: Category | None = None
        if category_id is not None:
            category = self.session.get(Category, category_id)
            if category is None:
                raise ValueError("Category not found")

        product.manufacturer_id = manufacturer.id if manufacturer is not None else None
        product.category_id = category.id if category is not None else None
        product.updated_at = utcnow()
        self.session.add(product)
        self.session.flush()
        sync_product_attributes(self.session, product.id or 0)

        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ValueError("Manufacturer name or slug already exists") from exc
        self.session.refresh(product)
        return product

    def _unique_manufacturer_slug(self, name: str) -> str:
        base = _slugify(name) or "manufacturer"
        candidate = base
        suffix = 2
        while (
            self.session.exec(
                select(Manufacturer.id).where(col(Manufacturer.slug) == candidate)
            ).first()
            is not None
        ):
            candidate = f"{base}-{suffix}"
            suffix += 1
        return candidate

    def get_product(self, product_id: int) -> Product | None:
        return self.session.get(Product, product_id)

    def get_manufacturer(self, manufacturer_id: int | None) -> Manufacturer | None:
        if manufacturer_id is None:
            return None
        return self.session.get(Manufacturer, manufacturer_id)

    def get_category(self, category_id: int | None) -> Category | None:
        if category_id is None:
            return None
        return self.session.get(Category, category_id)

    def get_product_detail(self, product_id: int) -> ProductDetail | None:
        product = self.get_product(product_id)
        if product is None:
            return None

        sources = self.list_product_sources(product_id)
        sizes = normalize_sizes(
            size
            for source in sources
            for size in (source.link.sizes or [])
            if isinstance(size, str) and size.strip()
        )
        available_sources = [
            source
            for source in sources
            if source.link.price is not None
            and source.link.availability != "out_of_stock"
        ]
        prices = [source.link.price for source in available_sources]
        max_prices = [
            source.link.price_max
            if source.link.price_max is not None
            else source.link.price
            for source in available_sources
            if source.link.price is not None
        ]
        scraped_times = [
            source.link.last_scraped_at
            for source in sources
            if source.link.last_scraped_at is not None
        ]
        image_url = product.image_url or next(
            (source.link.image_url for source in sources if source.link.image_url),
            None,
        )
        currency = next(
            (
                source.link.currency
                for source in available_sources
                if source.link.currency
            ),
            None,
        )
        if currency is None:
            currency = next(
                (source.link.currency for source in sources if source.link.currency),
                None,
            )

        return ProductDetail(
            product=product,
            sources=sources,
            sizes=sizes,
            price_min=min(prices) if prices else None,
            price_max=max(max_prices) if max_prices else None,
            size_prices=_size_prices(sources),
            currency=currency,
            last_scraped_at=max(scraped_times) if scraped_times else None,
            image_url=image_url,
            manufacturer=self.get_manufacturer(product.manufacturer_id),
            category=self.get_category(product.category_id),
        )

    def list_product_sources(self, product_id: int) -> list[ProductSourceView]:
        statement = (
            select(ProductSource, Source)
            .join(Source, col(ProductSource.source_id) == col(Source.id))
            .where(col(ProductSource.product_id) == product_id)
            .order_by(col(Source.slug), col(ProductSource.id))
        )
        return [
            ProductSourceView(
                link=row[0],
                source=row[1],
                sizes=normalize_sizes(row[0].sizes or []),
            )
            for row in self.session.exec(statement).all()
        ]

    def list_product_source_rows(
        self,
        *,
        show_all: bool = False,
    ) -> list[ProductSourceRow]:
        statement = (
            select(ProductSource, Source, Product)
            .join(Source, col(ProductSource.source_id) == col(Source.id))
            .join(Product, col(ProductSource.product_id) == col(Product.id))
            .order_by(
                col(Product.title),
                col(Source.slug),
                col(ProductSource.id),
            )
        )
        if not show_all:
            statement = statement.where(col(ProductSource.last_error).is_not(None))
        return [
            ProductSourceRow(link=row[0], source=row[1], product=row[2])
            for row in self.session.exec(statement).all()
        ]

    def get_product_source_row(self, link_id: int) -> ProductSourceRow | None:
        statement = (
            select(ProductSource, Source, Product)
            .join(Source, col(ProductSource.source_id) == col(Source.id))
            .join(Product, col(ProductSource.product_id) == col(Product.id))
            .where(col(ProductSource.id) == link_id)
        )
        row = self.session.exec(statement).first()
        if row is None:
            return None
        return ProductSourceRow(link=row[0], source=row[1], product=row[2])

    def update_product_source_url(
        self,
        *,
        link_id: int,
        url: str,
    ) -> ProductSource:
        cleaned_url = url.strip()
        validate_url(cleaned_url)

        link = self.session.get(ProductSource, link_id)
        if link is None:
            raise ValueError("Product source not found")

        existing = self.session.exec(
            select(ProductSource).where(
                col(ProductSource.source_id) == link.source_id,
                col(ProductSource.url) == cleaned_url,
                col(ProductSource.id) != link.id,
            )
        ).first()
        if existing is not None:
            raise ValueError("This URL is already linked to another product")

        link.url = cleaned_url
        link.last_error = None
        link.updated_at = utcnow()
        self.session.add(link)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ValueError("This URL is already linked to another product") from exc
        self.session.refresh(link)
        return link

    def list_export_rows(
        self,
        source_id: int,
        *,
        manufacturer_slugs: list[str] | None = None,
    ) -> list[tuple[Product, Manufacturer | None, Category | None, ProductSource]]:
        statement = (
            select(Product, Manufacturer, Category, ProductSource)
            .join(
                ProductSource,
                col(ProductSource.product_id) == col(Product.id),
            )
            .outerjoin(
                Manufacturer,
                col(Product.manufacturer_id) == col(Manufacturer.id),
            )
            .outerjoin(
                Category,
                col(Product.category_id) == col(Category.id),
            )
            .where(col(ProductSource.source_id) == source_id)
            .order_by(col(Product.id), col(ProductSource.id))
        )
        if manufacturer_slugs:
            statement = statement.where(col(Manufacturer.slug).in_(manufacturer_slugs))
        return [tuple(row) for row in self.session.exec(statement).all()]

    def list_product_shops(self, *, enabled_only: bool = True) -> list[Source]:
        statement = select(Source).where(col(Source.kind) == "products")
        if enabled_only:
            statement = statement.where(col(Source.enabled).is_(True))
        statement = statement.order_by(col(Source.slug))
        return list(self.session.exec(statement).all())

    def list_source_links(
        self,
        source_id: int,
        *,
        due_before: datetime | None = None,
    ) -> list[ProductSource]:
        statement = select(ProductSource).where(
            col(ProductSource.source_id) == source_id
        )
        if due_before is not None:
            statement = statement.where(
                or_(
                    col(ProductSource.last_scraped_at).is_(None),
                    col(ProductSource.last_scraped_at) < due_before,
                )
            )
        statement = statement.order_by(col(ProductSource.id))
        return list(self.session.exec(statement).all())

    def list_product_links(
        self,
        product_id: int,
        *,
        due_before: datetime | None = None,
    ) -> list[ProductSource]:
        statement = select(ProductSource).where(
            col(ProductSource.product_id) == product_id
        )
        if due_before is not None:
            statement = statement.where(
                or_(
                    col(ProductSource.last_scraped_at).is_(None),
                    col(ProductSource.last_scraped_at) < due_before,
                )
            )
        statement = statement.order_by(
            col(ProductSource.source_id),
            col(ProductSource.id),
        )
        return list(self.session.exec(statement).all())

    def create_product(
        self,
        *,
        title: str,
        image_url: str | None = None,
        manufacturer_id: int | None = None,
        category_id: int | None = None,
    ) -> Product:
        cleaned_title = title.strip()
        if not cleaned_title:
            raise ValueError("Product title is required")
        cleaned_image = _clean_optional(image_url)
        if (
            manufacturer_id is not None
            and self.get_manufacturer(manufacturer_id) is None
        ):
            raise ValueError("Manufacturer not found")
        if category_id is not None and self.get_category(category_id) is None:
            raise ValueError("Category not found")

        now = utcnow()
        product = Product(
            title=cleaned_title,
            image_url=cleaned_image,
            manufacturer_id=manufacturer_id,
            category_id=category_id,
            created_at=now,
            updated_at=now,
        )
        self.session.add(product)
        self.session.commit()
        self.session.refresh(product)
        return product

    def add_product_source(
        self,
        *,
        product_id: int,
        source_id: int,
        url: str,
    ) -> ProductSource:
        validate_url(url)
        if self.get_product(product_id) is None:
            raise ValueError("Product not found")

        source = self.session.get(Source, source_id)
        if source is None or source.kind != "products":
            raise ValueError("Product source not found")

        existing = self.session.exec(
            select(ProductSource).where(
                col(ProductSource.source_id) == source_id,
                col(ProductSource.url) == url,
            )
        ).first()
        if existing is not None:
            raise ValueError("This URL is already linked to a product")

        now = utcnow()
        link = ProductSource(
            product_id=product_id,
            source_id=source_id,
            url=url,
            sizes=[],
            created_at=now,
            updated_at=now,
        )
        self.session.add(link)
        self.session.commit()
        self.session.refresh(link)
        return link

    def remove_product_source(self, *, product_id: int, link_id: int) -> bool:
        link = self.session.exec(
            select(ProductSource).where(
                col(ProductSource.id) == link_id,
                col(ProductSource.product_id) == product_id,
            )
        ).first()
        if link is None:
            return False
        self.session.delete(link)
        self.session.commit()
        return True

    def update_scraped_source(
        self,
        link: ProductSource,
        scraped: ScrapedProduct,
        *,
        scraped_at: datetime,
    ) -> None:
        link.external_id = scraped.external_id
        link.title = scraped.title
        link.image_url = scraped.image_url
        link.price = scraped.price
        link.price_max = scraped.price_max
        link.currency = scraped.currency
        link.availability = scraped.availability
        link.sizes = normalize_sizes(scraped.sizes)
        link.variants = variant_records(scraped.variants)
        link.raw_data = scraped.raw_data
        link.last_scraped_at = scraped_at
        link.last_error = None
        link.updated_at = scraped_at
        self.session.add(link)
        sync_offer(self.session, link)

    def mark_source_error(
        self,
        link: ProductSource,
        error: str,
        *,
        updated_at: datetime,
    ) -> None:
        link.last_error = error
        link.updated_at = updated_at
        self.session.add(link)


def _slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = "".join(
        character for character in normalized if not unicodedata.combining(character)
    )
    normalized = re.sub(r"[^0-9a-z]+", "-", normalized.casefold())
    return normalized.strip("-")


def _available_offer_condition() -> Any:
    return or_(
        col(ProductSource.availability).is_(None),
        col(ProductSource.availability) != "out_of_stock",
    )


def _available_variant_condition() -> Any:
    return or_(
        col(ProductSourceVariant.availability).is_(None),
        col(ProductSourceVariant.availability) != "out_of_stock",
    )


def _in_stock_condition() -> Any:
    link = aliased(ProductSource)
    return exists(
        select(link.id).where(
            link.product_id == Product.id,
            link.price.is_not(None),
            or_(
                link.availability.is_(None),
                link.availability != "out_of_stock",
            ),
        )
    )


def _attribute_filter_condition(kind: str, values: list[str]) -> Any:
    attribute = aliased(ProductAttribute)
    return exists(
        select(attribute.id).where(
            attribute.product_id == Product.id,
            attribute.kind == kind,
            attribute.value.in_(values),
        )
    )


def _matched_price_expression(kind: str, values: list[str]) -> Any:
    link = aliased(ProductSource)
    variant = aliased(ProductSourceVariant)
    return (
        select(func.min(variant.price))
        .join(link, variant.product_source_id == link.id)
        .where(
            link.product_id == Product.id,
            variant.kind == kind,
            variant.value.in_(values),
            variant.price.is_not(None),
            or_(
                variant.availability.is_(None),
                variant.availability != "out_of_stock",
            ),
        )
        .correlate(Product)
        .scalar_subquery()
    )


def _attribute_price_expression(kind: str, values: list[str]) -> Any:
    attribute = aliased(ProductAttribute)
    return (
        select(func.min(attribute.price_min))
        .where(
            attribute.product_id == Product.id,
            attribute.kind == kind,
            attribute.value.in_(values),
            attribute.price_min.is_not(None),
        )
        .correlate(Product)
        .scalar_subquery()
    )


def _offer_price_expression() -> Any:
    link = aliased(ProductSource)
    return (
        select(func.min(link.price))
        .where(
            link.product_id == Product.id,
            link.price.is_not(None),
            or_(
                link.availability.is_(None),
                link.availability != "out_of_stock",
            ),
        )
        .correlate(Product)
        .scalar_subquery()
    )


def _size_prices(sources: list[ProductSourceView]) -> list[ProductSizePrice]:
    best: dict[str, tuple[Decimal, str | None, str]] = {}
    for source in sources:
        if source.link.availability == "out_of_stock":
            continue
        for variant in source.link.variants or []:
            if not isinstance(variant, dict):
                continue
            if variant.get("kind", "size") != "size":
                continue
            size = variant.get("size")
            price = _to_decimal(variant.get("price"))
            if not isinstance(size, str) or not size or price is None:
                continue
            if variant.get("availability") == "out_of_stock":
                continue
            current = best.get(size)
            if current is None or price < current[0]:
                currency = variant.get("currency")
                best[size] = (
                    price,
                    currency if isinstance(currency, str) else source.link.currency,
                    source.source.slug,
                )
    return [
        ProductSizePrice(
            size=size,
            price=price,
            currency=currency,
            source_slug=source_slug,
        )
        for size, (price, currency, source_slug) in sorted(
            best.items(),
            key=lambda item: size_sort_key(item[0]),
        )
    ]


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None
