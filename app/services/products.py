from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, or_, select

from app.models.category import Category
from app.models.common import utcnow
from app.models.manufacturer import Manufacturer
from app.models.product import Product
from app.models.product_source import ProductSource
from app.models.source import Source
from app.scrapers.base import ScrapedProduct, variant_records
from app.scrapers.http import validate_url
from app.services.sizes import normalize_sizes, size_sort_key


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
        available = or_(
            col(ProductSource.availability).is_(None),
            col(ProductSource.availability) != "out_of_stock",
        )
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
            .order_by(col(Product.updated_at).desc(), col(Product.id).desc())
        )
        conditions = []
        if q:
            conditions.append(col(Product.title).ilike(f"%{q}%"))
        if category_slug:
            conditions.append(col(Category.slug) == category_slug)
        if manufacturer_slug:
            conditions.append(col(Manufacturer.slug) == manufacturer_slug)

        for condition in conditions:
            count_statement = count_statement.where(condition)
            statement = statement.where(condition)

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

        return ProductPage(
            products=products,
            total=total,
            page=page,
            pages=pages,
            per_page=per_page,
        )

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


def _size_prices(sources: list[ProductSourceView]) -> list[ProductSizePrice]:
    best: dict[str, tuple[Decimal, str | None, str]] = {}
    for source in sources:
        if source.link.availability == "out_of_stock":
            continue
        for variant in source.link.variants or []:
            if not isinstance(variant, dict):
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
