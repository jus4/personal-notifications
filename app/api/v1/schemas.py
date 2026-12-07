from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class TokenRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class ManufacturerRef(BaseModel):
    id: int
    name: str
    slug: str


class CategoryRef(BaseModel):
    id: int
    name: str
    slug: str


class ProductListItem(BaseModel):
    id: int
    title: str
    image_url: str | None = None
    manufacturer: ManufacturerRef | None = None
    category: CategoryRef | None = None
    source_count: int
    price_min: Decimal | None = None
    price_max: Decimal | None = None
    currency: str | None = None
    last_scraped_at: datetime | None = None


class ProductListResponse(BaseModel):
    items: list[ProductListItem]
    total: int
    page: int
    per_page: int
    pages: int


class ProductSourceShop(BaseModel):
    id: int
    slug: str


class ProductVariantItem(BaseModel):
    size: str
    price: Decimal | None = None
    currency: str | None = None
    availability: str | None = None
    list_price: Decimal | None = None


class ProductSourceItem(BaseModel):
    id: int
    source: ProductSourceShop
    url: str
    external_id: str | None = None
    title: str | None = None
    image_url: str | None = None
    price_min: Decimal | None = None
    price_max: Decimal | None = None
    currency: str | None = None
    availability: str | None = None
    sizes: list[str] = Field(default_factory=list)
    variants: list[ProductVariantItem] = Field(default_factory=list)
    last_scraped_at: datetime | None = None
    last_error: str | None = None


class ProductSourcesResponse(BaseModel):
    items: list[ProductSourceItem]
    total: int


class ProductSizePrice(BaseModel):
    size: str
    price: Decimal
    currency: str | None = None
    source_slug: str


class ProductDetailResponse(BaseModel):
    id: int
    title: str
    image_url: str | None = None
    manufacturer: ManufacturerRef | None = None
    category: CategoryRef | None = None
    source_count: int
    price_min: Decimal | None = None
    price_max: Decimal | None = None
    currency: str | None = None
    last_scraped_at: datetime | None = None
    sizes: list[str] = Field(default_factory=list)
    size_prices: list[ProductSizePrice] = Field(default_factory=list)
    sources: list[ProductSourceItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ProductCategoryItem(BaseModel):
    id: int
    name: str
    slug: str
    product_count: int


class ProductCategoriesResponse(BaseModel):
    items: list[ProductCategoryItem]
