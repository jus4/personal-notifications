from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from app.models.product_source import ProductSource
from app.models.source import Source
from app.services.sizes import SizeSystem, normalize_sizes

_BARE_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")


@dataclass(slots=True)
class SizeMigrationChange:
    link_id: int
    source_slug: str
    before: list[str]
    after: list[str]


@dataclass(slots=True)
class SizeMigrationReport:
    scanned: int = 0
    changed: int = 0
    unchanged: int = 0
    dry_run: bool = False
    changes: list[SizeMigrationChange] = field(default_factory=list)
    changed_per_source: dict[str, int] = field(default_factory=dict)


def normalize_stored_product_sizes(
    session: Session,
    *,
    source_slug: str | None = None,
    dry_run: bool = True,
) -> SizeMigrationReport:
    """Normalize sizes stored on product source offers."""
    statement = (
        select(ProductSource, Source)
        .join(Source, col(ProductSource.source_id) == col(Source.id))
        .order_by(col(Source.slug), col(ProductSource.id))
    )
    if source_slug is not None:
        statement = statement.where(col(Source.slug) == source_slug)

    report = SizeMigrationReport(dry_run=dry_run)
    try:
        for link, source in session.exec(statement).all():
            report.scanned += 1
            before = list(link.sizes or [])
            after = normalize_sizes(before, system=_default_size_system(source, before))
            if after == before:
                report.unchanged += 1
                continue

            report.changed += 1
            report.changed_per_source[source.slug] = (
                report.changed_per_source.get(source.slug, 0) + 1
            )
            report.changes.append(
                SizeMigrationChange(
                    link_id=link.id or 0,
                    source_slug=source.slug,
                    before=before,
                    after=after,
                )
            )
            if not dry_run:
                link.sizes = after
                session.add(link)

        if dry_run:
            session.rollback()
        else:
            session.commit()
    except Exception:
        session.rollback()
        raise

    return report


def _default_size_system(source: Source, sizes: list[object]) -> SizeSystem:
    if source.adapter != "bergfreunde_html":
        return "EU"

    numbers: list[float] = []
    for size in sizes:
        if not isinstance(size, str):
            continue
        text = size.strip().replace(",", ".")
        if _BARE_NUMBER_RE.fullmatch(text):
            numbers.append(float(text))

    # Bergfreunde stores Five Ten men's shoes in UK sizes without a prefix.
    # Their EU sizes for the same catalogue are 24 and above.
    if numbers and max(numbers) <= 20:
        return "UK"
    return "EU"
