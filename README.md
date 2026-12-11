# Notification Service

A personal project for data scraping web sources and notifications service. Scrapes jobs from few different sources and has notification service via websocket when new job entries are added to database. For products support is for few different webshops mainly for outdoor product shops. Actual products and product sources are still inserted manually but will implement LLM based implementation in the future.
Build with FastAPI, SQLModel and Alembic.

## Websocket client
`scripts/notification-service.py` is a sample script for communication via websocket. Current notifications uses dunst but can be changed to any cli based notification.

## Screenshots

| Jobs | Products |
| --- | --- |
| ![Jobs page](screenshot_jobs.png) | ![Products page](screenshot_products.png) |

## Features
- Job scaping support for duunitori and Jobly
- Product scaping support for the following webshops
    - Varuste.net
    - Bergfreunde
    - Aminopörssi
    - EpicTV
    - Tradeinn
    - Hardloop
- Websocket support for admin user for showing notifications on new jobs. `scripts` folder includes a sample script for websocket client that can be used as a running service and send notifications via `dunst`
- JWT-authenticated REST API (`/api/v1`) for an external frontend
- Admin management for managing sources, products and webshop sources
- Product source error management with URL testing and correction
- Manufacturer and category tracking for products with separate lookup tables
- One-time JSON snapshot export and ingest for production
- Basic cli for managing sources
- curl_cffi tp bypass Cloudflare on source configs
- External proxy support to configs if Cloudflare has blocked by IP
- BeautifulSoup for HTML scraping
- Nix-shell for development


## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- PostgreSQL


## Setup

Install dependencies:

```bash
uv sync
```

Create the local environment file:

```bash
cp .env.example .env
```

Apply database migrations:

```bash
uv run alembic upgrade head
```

### Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_URL` | required | PostgreSQL SQLAlchemy database URL |
| `TEST_DATABASE_URL` | required for tests | PostgreSQL database URL used by the test suite |
| `ENVIRONMENT` | `development` | Environment name |
| `LOG_LEVEL` | `INFO` | Application log level (`DEBUG`, `INFO`, `WARNING`, ...) |
| `SQL_ECHO` | `false` | Log SQL statements when enabled |
| `DB_CONNECT_TIMEOUT_SECONDS` | `5` | PostgreSQL connect timeout used for the startup check |
| `APP_PASSWORD` | empty | Login password; also used to obtain external API tokens and as the websocket API key |
| `SESSION_SECRET` | `dev-insecure-change-me` | Secret used to sign session cookies |
| `SESSION_COOKIE_NAME` | `notification_session` | Name of the session cookie |
| `SESSION_MAX_AGE` | `2592000` | Session lifetime in seconds (30 days) |
| `API_JWT_SECRET` | `dev-insecure-api-secret-change-me` | Secret used to sign external API JWTs; use at least 32 characters in production |
| `API_TOKEN_TTL_SECONDS` | `3600` | External API token lifetime in seconds |
| `CORS_ALLOWED_ORIGINS` | empty | Comma-separated browser origins allowed to call `/api/v1`; empty disables CORS |
| `SCRAPER_USER_AGENT` | `notification-service/0.1` | `User-Agent` header used for JSON scrape requests |
| `SCRAPER_IMPERSONATE` | `chrome` | Browser TLS fingerprint impersonated for HTML scrape requests; empty disables impersonation |
| `SCRAPER_HTML_USER_AGENT` | empty | `User-Agent` used for plain HTML requests (falls back to `SCRAPER_USER_AGENT`) |
| `SCRAPER_PROXY_URL` | empty | Optional HTTP(S) proxy for all scrape requests |
| `SCRAPER_HTML_PROXY_URL` | empty | Optional HTTP(S) proxy for HTML sources (falls back to `SCRAPER_PROXY_URL`) |
| `SCRAPER_TIMEOUT_SECONDS` | `15` | Timeout for scrape requests in seconds |
| `SCRAPE_INTERVAL_SECONDS` | `10800` | Job scrape slot interval during active hours; `0` disables the job scheduler |
| `SCRAPE_ACTIVE_START_HOUR` | `6` | First hour of the scheduler's active window in `Europe/Helsinki` |
| `SCRAPE_ACTIVE_END_HOUR` | `21` | Last hour of the scheduler's active window in `Europe/Helsinki` |
| `PRODUCT_SCRAPE_INTERVAL_SECONDS` | `86400` | Minimum age before a product offer is scraped again; `0` disables the product scheduler |
| `NOTIFICATION_INTERVAL_SECONDS` | `3600` | How often connected websocket clients are reminded about unread jobs; `0` disables the reminder task |
| `JOB_RESHOW_AFTER_SECONDS` | `1800` | Minimum time before an unread job can be sent to the same user again |
| `JOB_RECENCY_DAYS` | `30` | After a user has acknowledged a job, only jobs posted within this many days are notified |
| `REDIS_URL` | empty | Optional Redis URL for the distributed scrape lock; empty uses the in-process lock |
| `REDIS_KEY_PREFIX` | `notification` | Prefix for Redis lock keys |
| `REDIS_SOCKET_TIMEOUT_SECONDS` | `2` | Socket timeout for Redis operations |
| `SCRAPE_LOCK_TTL_SECONDS` | `60` | Redis scrape lock TTL; renewed while a scrape is running |
| `SCRAPE_LOCK_RENEW_INTERVAL_SECONDS` | `TTL / 3` | How often to renew the Redis scrape lock |
| `SCRAPE_LOCK_WAIT_TIMEOUT_SECONDS` | empty | Max seconds manual scrapes wait for the lock; empty waits indefinitely |

`APP_PASSWORD` is required when `ENVIRONMENT=production`. `SESSION_SECRET` and
`API_JWT_SECRET` must be changed from their development defaults in production.

Use `uv run` for all Python commands, or activate the project virtualenv first:

```bash
source .venv/bin/activate
```

Running bare `python` may use a different interpreter (for example, the Nix
shell Python) that does not have the project dependencies installed.

## Run the API

```bash
uv run uvicorn app.main:app --reload
```

Health endpoints:

- `GET /health`
- `GET /health/db`
- `GET /health/redis` (`disabled` when `REDIS_URL` is unset)

On startup the app checks the database connection and that `alembic_version`
exists. If the database is unreachable or not migrated, startup aborts with an
error log instead of serving requests. Application logs go to stderr and honor
`LOG_LEVEL`.


## External API

The external frontend API is available under `/api/v1`. All endpoints except
`POST /api/v1/auth/token` require a Bearer token. Tokens are JWTs signed with
`API_JWT_SECRET` and expire after `API_TOKEN_TTL_SECONDS`.

Request a token with the configured `APP_PASSWORD`:

```bash
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/token \
  -H 'Content-Type: application/json' \
  -d '{"password":"<APP_PASSWORD>"}' | jq -r .access_token)
```

Use the token on subsequent requests:

```bash
curl -s http://localhost:8000/api/v1/products \
  -H "Authorization: Bearer $TOKEN"
```

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/v1/auth/token` | Exchange the app password for a JWT |
| `GET` | `/api/v1/products` | Paginated product list |
| `GET` | `/api/v1/products/{id}` | Product detail |
| `GET` | `/api/v1/products/{id}/sources` | Shop offers linked to a product |
| `GET` | `/api/v1/product-categories` | Product categories with product counts |
| `GET` | `/api/v1/product-filters` | Filter facets for a category |

`GET /api/v1/products` accepts `page`, `per_page` (1-100, default 24), `q`
(title search), `category` (category slug), `manufacturer` (manufacturer
slug), `length` (a normalized rope length such as `70` or `70 m`),
`in_stock` (only products with an in-stock offer), and `sort` (`price` or
`-price`). The response contains `items`, `total`, `page`, `per_page`, and
`pages`. Prices are serialized as decimal strings.

When `length` is set, each item includes a `matched` block with the cheapest
in-stock offer for that length (`price_min`, `currency`, `source_slug`, `url`)
and `available_lengths`, the product's in-stock lengths in numeric order.
`sort=price` uses the matched variant price when a length filter is active,
otherwise the product-wide minimum.

`GET /api/v1/product-filters?category=ropes` returns facet values with counts:
`length` (unit and values) and `manufacturer`.

Product prices are exposed as `price_min` and `price_max`. Both are calculated
from in-stock variants only: `price_min` is the cheapest available size at any
shop (the "from" price), and `price_max` is the most expensive available size.
Shop offers whose availability is `out_of_stock` are ignored. When a shop has a
single price or its variants do not carry prices, `price_max` equals
`price_min`.

`GET /api/v1/products/{id}` includes the product's linked shop offers inline
under `sources`. Each source includes its available `sizes`, normalized
`variants` (with `kind`, `value`, `unit`, `label`, optional `color`, per-variant
`price`, `currency`, `availability`, and optional `list_price`), and its own
`price_min`/`price_max`. The response also includes `size_prices`, the cheapest
in-stock price for each canonical EU size across all shops. The top-level `sizes`
union is kept for compatibility. Products without linked offers return
`"sources": []`. The `GET /api/v1/products/{id}/sources` endpoint remains
available when only the offers are needed.

Invalid, missing, or expired tokens return `401`. The frontend should request a
new token and retry the request.

For a browser frontend on another origin, set `CORS_ALLOWED_ORIGINS` to a
comma-separated allowlist such as:

```bash
CORS_ALLOWED_ORIGINS=http://localhost:5173,https://shop.example.com
```

Leave it empty to disable cross-origin requests. Do not use `*`; the API
deliberately restricts CORS to explicitly configured origins.


## Manage sources

Sources can also be managed from the web UI at `/sources`, linked in the header
navigation. The page supports adding, editing, enabling/disabling, and deleting
both job and product sources. Scraper config is entered as a JSON object in a
text field. Deleting a source is blocked while product offers are linked to it.

Source configs

```bash
uv run python -m app.cli sources add \
  --slug jobly \
  --kind jobs \
  --adapter jobly_html \
  --url '<jobly-url>' \
  --config-json '{
    "http": {
      "client": "curl_cffi",
      "impersonate": "none",
      "user_agent": "curl/8.14.1",
      "proxy_env": "SCRAPER_HTML_PROXY_URL",
      "timeout_seconds": 30
    }
  }'
```

JSON sources default to `httpx`. Set `http.client` to `curl_cffi`
explicitly when a JSON source needs browser impersonation or the proxy.
The proxy URL itself stays in an environment variable; store only its name
in `proxy_env`:

```bash
uv run python -m app.cli sources add \
  --slug aminoporssi \
  --kind products \
  --adapter aminoporssi_shopify \
  --url https://www.aminoporssi.fi/ \
  --config-json '{
    "http": {
      "client": "curl_cffi",
      "impersonate": "chrome",
      "proxy_env": "SCRAPER_HTML_PROXY_URL",
      "timeout_seconds": 30
    }
  }'
```

Create or update a source by slug with the CLI:

## Run scraping

Run one source:

```bash
uv run python -m app.cli scrape --source duunitori
```

Run all enabled sources of a kind:

```bash
uv run python -m app.cli scrape --kind jobs
uv run python -m app.cli scrape --kind products
```

### Scheduler

The FastAPI process runs a single in-process scheduler when
`SCRAPE_INTERVAL_SECONDS` or `PRODUCT_SCRAPE_INTERVAL_SECONDS` is positive.
It uses the `Europe/Helsinki` timezone and does not poll while waiting:

- Job scrapes run at slots from `SCRAPE_ACTIVE_START_HOUR` to
  `SCRAPE_ACTIVE_END_HOUR`, spaced by `SCRAPE_INTERVAL_SECONDS`. With the
  defaults, that is 06:00, 09:00, 12:00, 15:00, 18:00, and 21:00.
- Product scraping runs once per day together with the first morning job slot.
- No scheduler queries run during the night.
- If the process starts inside the active window, it runs one catch-up scrape
  and then continues with the normal slots.
- While at least one websocket client is connected, unread jobs are also
  re-sent every `NOTIFICATION_INTERVAL_SECONDS`. The reminder task opens no
  database connection when nobody is connected, and it stops once the client
  acknowledges jobs with `jobs_shown`.

Job and product scrapes share a lock, so scheduled runs skip and manual runs
wait when another scrape is active. When `REDIS_URL` is set, the lock is stored
in Redis with a renewed TTL, so overlapping instances (for example during a
rolling deployment) cannot scrape concurrently. If Redis is unreachable, the
lock falls back to the in-process lock and scraping continues on a single
instance. Keep the API at one instance unless the scheduler is moved out of the
app process.

The cron example below is an alternative for deployments that want to schedule
scraping outside the app. Do not run both cron and the in-process scheduler.

```cron
0 6,9,12,15,18,21 * * * cd /path/to/notification-service && /usr/bin/env uv run python -m app.cli scrape --kind jobs >> /tmp/notification-scrape.log 2>&1
0 6 * * * cd /path/to/notification-service && /usr/bin/env uv run python -m app.cli scrape --kind products >> /tmp/product-scrape.log 2>&1
```

Cron uses the host timezone. Set the server timezone to `Europe/Helsinki` or
adjust the hours accordingly.

## One-time product snapshot export and ingest

Product data is exported locally to a JSON snapshot and applied in production
without performing network requests.

```bash
# Local: export all products and offers to a snapshot
uv run python -m app.cli products export \
  --output data/products_all_sources.json

# Optional: limit the export to one source or manufacturer
uv run python -m app.cli products export \
  --source bergfreunde \
  --manufacturer la-sportiva \
  --output data/bergfreunde_products.json

# Production: apply the schema migration and ingest the snapshot
uv run alembic upgrade head
uv run python -m app.cli products ingest \
  --input data/products_all_sources.json
```

Use `--dry-run` with `products ingest` to validate the snapshot and roll back
all writes. The ingest is idempotent: products are matched by shop URL, existing
offers are refreshed, and manually edited product titles are preserved.

The snapshot format is version 4 and can contain offers from multiple product
sources, including per-size variants and price ranges. Legacy version 2 and 3
snapshots are still accepted. Snapshots exported before category support
(version 1) are rejected, so re-export before ingesting.

Without `--source`, `products export` includes every product source. These
commands are manual one-time tools and are not part of the schedulers or cron
examples above.

## Normalize product sizes

Product offer sizes are stored as EU sizes (`36`, `36.5`, `37`). The scrapers
normalize shop-specific labels such as `EU 36 1/2`, `EUR 34.5 (UK 2)`, and
`UK 10 (EUR 45)` before writing them. Non-shoe labels such as `M` and `XS/S`
are preserved.

To normalize sizes that are already stored in the database, run the migration
command. It defaults to a dry run and only writes with `--apply`:

```bash
uv run python -m app.cli products normalize-sizes --dry-run
uv run python -m app.cli products normalize-sizes --source bergfreunde --apply
```

The command is idempotent and reports the number of offers changed per product
source. `raw_data` keeps the original scraped labels.

## Backfill product variants

Offers scraped before per-size pricing was introduced have empty `variants` and
no `price_max`. The backfill command rebuilds both from the stored `raw_data`
without re-scraping. It also rebuilds the queryable variant and product-attribute
index used by variant-aware filters. It defaults to a dry run and only writes
with `--apply`:

```bash
uv run python -m app.cli products backfill-variants
uv run python -m app.cli products backfill-variants --apply
```

Offers whose adapter or raw data cannot be interpreted are left untouched.
Re-scraping an offer always writes the same normalized data.

## Tests and linting

Tests require a PostgreSQL server. Set `TEST_DATABASE_URL` to a dedicated test
database; the suite recreates its schema and will refuse to run against the same
database as `DATABASE_URL`.

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

## Architecture

```text
app/
  api/          FastAPI routes
  core/         application settings
  db/           engine, session, and metadata
  models/       Job, Source, Product, ProductSource, Manufacturer, Category models
  scrapers/     adapter protocols, HTTP helper, registry, source adapters
  services/     job/product repositories, scrape orchestration, schedulers
  cli.py        source management and scrape CLI
migrations/     Alembic migrations
tests/          unit and service tests
```

Scrape flow:

```text
Job:      Source row -> adapter registry -> ScrapedJob -> jobs table
Product:  Source row + ProductSource URL -> adapter registry
          -> ScrapedProduct -> product_sources table
```

### Database models

`jobs`:

- `external_id`
- `source`
- `title`
- `scraped_at`
- `date_posted`
- `raw_data`

`jobs` has a unique constraint on `(source, external_id)`.

`sources`:

- `slug`
- `kind` (`jobs` or `products`)
- `adapter`
- `url`
- `enabled`
- `config`
- `created_at`
- `updated_at`

For products, a Source is a webshop. Its `url` is optional because individual
product URLs live on `product_sources`.

`products`:

- `title`
- `image_url`
- `manufacturer_id`
- `category_id`
- `created_at`
- `updated_at`

`manufacturers`:

- `name`
- `slug`
- `created_at`
- `updated_at`

`categories`:

- `name`
- `slug`
- `created_at`
- `updated_at`

`product_sources`:

- `product_id`
- `source_id`
- `url`
- `external_id`
- `title`
- `image_url`
- `price`
- `price_max`
- `currency`
- `availability`
- `sizes`
- `variants`
- `raw_data`
- `last_scraped_at`
- `last_error`
- `created_at`
- `updated_at`

`product_sources` has a unique constraint on `(source_id, url)`.


## Product aggregation and linking

A `Product` is the canonical product (for example La Sportiva Solution). Each
`product_sources` row links that product to a shop-specific URL and stores the
latest scraped price range, per-size variants, sizes, availability, image, and
raw data.

Product prices differ by size, so the stored `price` is the cheapest in-stock
variant (the "from" price) and `price_max` is the most expensive in-stock
variant. Out-of-stock variants never contribute to either value. The normalized
`variants` list keeps each size's price and availability so the API can compare
shops per size.

Variants are also written to `product_source_variants` for querying, and
filterable product-level values such as rope lengths are written to
`product_attributes`. Rope lengths are normalized to metres (`50 m`, `50m`,
`164 ft`, and bare values under the `ropes` category all become length `50`).
The JSONB `variants` column remains the adapter projection; the tables are the
search index and are rebuilt by scraping, snapshot ingest, or
`products backfill-variants`.

The product UI supports:

- creating canonical products with a title and optional image;
- setting or creating a manufacturer and assigning a category from the product
  detail page;
- linking and unlinking shop product URLs;
- viewing per-shop price ranges, sizes, availability, scrape times, and errors;
- viewing the lowest linked price, the price range, and each shop's available
  sizes under the shop in the offers table;
- reviewing failed product offers at `/product-sources`, testing a corrected
  URL, and saving it without clearing existing scraped offer data.

The `/product-sources` page shows only offers with a `last_error` by default.
Use `Show all` to include healthy offers. Testing a URL fetches the candidate
page with the shop adapter and compares the scraped result to the linked
product using the stored external ID first, then a normalized title match.
Testing does not update the database; only `Save URL` clears the error.

Shop rows are managed with the CLI, for example:

```bash
uv run python -m app.cli sources add \
  --slug bergfreunde \
  --kind products \
  --adapter bergfreunde_html \
  --config-json '{"http": {"impersonate": "chrome"}}'
```
