from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.v1.schemas import (
    ProductCategoriesResponse,
    ProductCategoryItem,
)
from app.core.security import require_bearer_token
from app.db.session import SessionDep
from app.services.products import ProductRepository

router = APIRouter(prefix="/product-categories", tags=["api-product-categories"])

BearerAuth = Annotated[None, Depends(require_bearer_token)]


@router.get("", response_model=ProductCategoriesResponse)
def list_product_categories(
    session: SessionDep,
    _: BearerAuth,
) -> ProductCategoriesResponse:
    rows = ProductRepository(session).list_categories()
    return ProductCategoriesResponse(
        items=[
            ProductCategoryItem(
                id=category.id or 0,
                name=category.name,
                slug=category.slug,
                product_count=product_count,
            )
            for category, product_count in rows
        ]
    )
