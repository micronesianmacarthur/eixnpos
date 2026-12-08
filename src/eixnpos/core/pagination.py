"""List pagination: the parameters and the response shape every list endpoint shares.

`docs/spec/README.md` §6 fixes both: `page` is 1-based, `page_size` defaults to 25 and is
clamped to 100, and the body is `{count, page, page_size, pages, totals?, results[]}`. The
clamping and the error wording live here rather than in each view, because a screen that reads
two lists must not have to know which one answers a different shape.

Reading the parameters is deliberately forgiving only where the convention says so: a missing
value takes its default and a `page_size` outside the range is clamped, while a value that is
not a whole number, or a `page` below 1, is a `400` field error — silently reading page 0 as
page 1 would hide a client bug behind a plausible page of results.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from django.db.models import QuerySet
from rest_framework.exceptions import ValidationError

#: The convention's defaults; a screen that shows 25 rows gets them without asking (§6).
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


def page_params(raw_page: Any, raw_page_size: Any) -> tuple[int, int]:
    """Read `page` and `page_size` from query values, applying the §6 defaults and clamp.

    Returns a usable `(page, page_size)` pair or raises a field error naming the offending
    parameter. `page_size` is clamped into ``1..MAX_PAGE_SIZE``; `page` must already be 1-based.
    """
    page = _whole_number(raw_page, "page", default=1)
    if page < 1:
        raise ValidationError({"page": ["Page must be 1 or greater."]})
    page_size = _whole_number(raw_page_size, "page_size", default=DEFAULT_PAGE_SIZE)
    return page, min(max(page_size, 1), MAX_PAGE_SIZE)


def paginate[T](
    items: QuerySet[T],
    *,
    page: int,
    page_size: int,
    serialize: Callable[[T], Any],
) -> dict[str, Any]:
    """Cut one page out of a queryset and shape the `§6` body around it.

    `items` is a queryset (so the count and the slice are two SQL statements over the same
    filter) and `serialize` turns one row into its response object. Asking for a page past the
    end returns an empty `results` with the true `count`: the screen keeps its pager rather
    than being told the list is empty.
    """
    total = items.count()
    offset = (page - 1) * page_size
    return {
        "count": total,
        "page": page,
        "page_size": page_size,
        "pages": math.ceil(total / page_size),
        "results": [serialize(row) for row in items[offset : offset + page_size]],
    }


def _whole_number(raw: Any, field: str, *, default: int) -> int:
    """Parse one query value as an integer, or answer the `400` the client can act on."""
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except TypeError, ValueError:
        raise ValidationError({field: ["Enter a whole number."]}) from None
