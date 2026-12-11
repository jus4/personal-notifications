from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.v1.schemas import (
    ProductFilterGroup,
    ProductFiltersResponse,
    ProductFilterValue,
    ProductManufacturerFilter,
)
from app.core.security import require_bearer_token
from app.db.session import SessionDep
from app.services.products import ProductRepository

router = APIRouter(prefix="/product-filters", tags=["api-product-filters"])

BearerAuth = Annotated[None, Depends(require_bearer_token)]


@router.get("", response_model=ProductFiltersResponse)
def list_product_filters(
    session: SessionDep,
    _: BearerAuth,
    category: Annotated[str | None, Query(max_length=255)] = None,
    manufacturer: Annotated[str | None, Query(max_length=255)] = None,
) -> ProductFiltersResponse:
    filters = ProductRepository(session).list_product_filters(
        category_slug=category,
        manufacturer_slug=manufacturer,
    )
    return ProductFiltersResponse(
        length=(
            ProductFilterGroup(
                unit=filters.length.unit,
                values=[
                    ProductFilterValue(value=item.value, count=item.count)
                    for item in filters.length.values
                ],
            )
            if filters.length is not None
            else None
        ),
        manufacturer=[
            ProductManufacturerFilter(
                slug=item.slug,
                name=item.name,
                count=item.count,
            )
            for item in filters.manufacturer
        ],
    )
