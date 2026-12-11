from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.v1.schemas import (
    CategoryRef,
    ManufacturerRef,
    ProductDetailResponse,
    ProductListItem,
    ProductListResponse,
    ProductMatchedVariant,
    ProductSourceItem,
    ProductSourceShop,
    ProductSourcesResponse,
    ProductVariantItem,
)
from app.api.v1.schemas import (
    ProductSizePrice as ProductSizePriceResponse,
)
from app.core.security import require_bearer_token
from app.db.session import SessionDep
from app.models.category import Category
from app.models.manufacturer import Manufacturer
from app.services.products import (
    ProductCard,
    ProductDetail,
    ProductRepository,
    ProductSourceView,
)
from app.services.variant_values import canonical_filter_value

router = APIRouter(prefix="/products", tags=["api-products"])

BearerAuth = Annotated[None, Depends(require_bearer_token)]


@router.get("", response_model=ProductListResponse)
def list_products(
    session: SessionDep,
    _: BearerAuth,
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 24,
    q: Annotated[str | None, Query(max_length=200)] = None,
    category: Annotated[str | None, Query(max_length=255)] = None,
    manufacturer: Annotated[str | None, Query(max_length=255)] = None,
    length: Annotated[str | None, Query(max_length=32)] = None,
    in_stock: Annotated[bool, Query()] = False,
    sort: Annotated[str | None, Query(max_length=16)] = None,
) -> ProductListResponse:
    variant_filters: dict[str, list[str]] | None = None
    if length is not None:
        normalized_length = canonical_filter_value("length", length)
        if normalized_length is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid length filter",
            )
        variant_filters = {"length": [normalized_length]}
    if sort not in {None, "price", "-price"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid sort value",
        )

    result = ProductRepository(session).list_products(
        page=page,
        per_page=per_page,
        q=q.strip() if q else None,
        category_slug=category,
        manufacturer_slug=manufacturer,
        variant_filters=variant_filters,
        in_stock=in_stock,
        sort=sort,
    )
    return ProductListResponse(
        items=[_list_item(card) for card in result.products],
        total=result.total,
        page=result.page,
        per_page=result.per_page,
        pages=result.pages,
    )


@router.get("/{product_id}", response_model=ProductDetailResponse)
def get_product(
    product_id: int,
    session: SessionDep,
    _: BearerAuth,
) -> ProductDetailResponse:
    detail = ProductRepository(session).get_product_detail(product_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )
    return _detail(detail)


@router.get("/{product_id}/sources", response_model=ProductSourcesResponse)
def list_product_sources(
    product_id: int,
    session: SessionDep,
    _: BearerAuth,
) -> ProductSourcesResponse:
    repository = ProductRepository(session)
    if repository.get_product(product_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found",
        )

    sources = repository.list_product_sources(product_id)
    return ProductSourcesResponse(
        items=[_source_item(source) for source in sources],
        total=len(sources),
    )


def _manufacturer_ref(manufacturer: Manufacturer | None) -> ManufacturerRef | None:
    if manufacturer is None or manufacturer.id is None:
        return None
    return ManufacturerRef(
        id=manufacturer.id,
        name=manufacturer.name,
        slug=manufacturer.slug,
    )


def _category_ref(category: Category | None) -> CategoryRef | None:
    if category is None or category.id is None:
        return None
    return CategoryRef(
        id=category.id,
        name=category.name,
        slug=category.slug,
    )


def _list_item(card: ProductCard) -> ProductListItem:
    matched = card.matched
    return ProductListItem(
        id=card.product.id or 0,
        title=card.product.title,
        image_url=card.image_url,
        manufacturer=_manufacturer_ref(card.manufacturer),
        category=_category_ref(card.category),
        source_count=card.source_count,
        price_min=card.price_min,
        price_max=card.price_max,
        currency=card.currency,
        last_scraped_at=card.last_scraped_at,
        matched=(
            ProductMatchedVariant(
                kind=matched.kind,
                value=matched.value,
                unit=matched.unit,
                price_min=matched.price_min,
                currency=matched.currency,
                source_slug=matched.source_slug,
                url=matched.url,
            )
            if matched is not None
            else None
        ),
        available_lengths=card.available_lengths,
    )


def _detail(detail: ProductDetail) -> ProductDetailResponse:
    return ProductDetailResponse(
        id=detail.product.id or 0,
        title=detail.product.title,
        image_url=detail.image_url,
        manufacturer=_manufacturer_ref(detail.manufacturer),
        category=_category_ref(detail.category),
        source_count=len(detail.sources),
        price_min=detail.price_min,
        price_max=detail.price_max,
        currency=detail.currency,
        last_scraped_at=detail.last_scraped_at,
        sizes=detail.sizes,
        size_prices=[
            ProductSizePriceResponse(
                size=item.size,
                price=item.price,
                currency=item.currency,
                source_slug=item.source_slug,
            )
            for item in detail.size_prices
        ],
        sources=[_source_item(source) for source in detail.sources],
        created_at=detail.product.created_at,
        updated_at=detail.product.updated_at,
    )


def _source_item(source: ProductSourceView) -> ProductSourceItem:
    return ProductSourceItem(
        id=source.link.id or 0,
        source=ProductSourceShop(
            id=source.source.id or 0,
            slug=source.source.slug,
        ),
        url=source.link.url,
        external_id=source.link.external_id,
        title=source.link.title,
        image_url=source.link.image_url,
        price_min=source.link.price,
        price_max=(
            source.link.price_max
            if source.link.price_max is not None
            else source.link.price
        ),
        currency=source.link.currency,
        availability=source.link.availability,
        sizes=source.sizes,
        variants=[
            ProductVariantItem(
                size=variant.get("size", ""),
                kind=variant.get("kind"),
                value=variant.get("value"),
                unit=variant.get("unit"),
                label=variant.get("label"),
                color=variant.get("color"),
                price=variant.get("price"),
                currency=variant.get("currency"),
                availability=variant.get("availability"),
                list_price=variant.get("list_price"),
            )
            for variant in (source.link.variants or [])
            if isinstance(variant, dict)
            and (variant.get("size") or variant.get("value"))
        ],
        last_scraped_at=source.link.last_scraped_at,
        last_error=source.link.last_error,
    )
