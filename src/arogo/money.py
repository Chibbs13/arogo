"""Exact USD boundaries and price snapshots. No floating-point money arithmetic."""

import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BeforeValidator, PlainSerializer

SCALE = 1_000_000_000
MAX_NANOS = 9_000_000_000_000_000_000


def parse_usd(value) -> Decimal:
    if type(value) is int and value == 0:
        return Decimal(0)
    if isinstance(value, Decimal):
        text = format(value, "f")
    elif isinstance(value, str):
        text = value
    else:
        raise ValueError("Use an exact USD string, or integer zero.")
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,9})?", text):
        raise ValueError("USD must be nonnegative with at most nine decimal places.")
    result = Decimal(text)
    if result * SCALE > MAX_NANOS:
        raise ValueError("USD exceeds the supported limit.")
    return result


def nanos(value: Decimal) -> int:
    return int(value * SCALE)


def usd(value: int) -> int | str:
    return 0 if value == 0 else format(Decimal(value) / SCALE, "f")


USD = Annotated[
    Decimal,
    BeforeValidator(parse_usd),
    PlainSerializer(lambda value: usd(nanos(value)), return_type=int | str),
]


@dataclass(frozen=True)
class Price:
    revision: str
    valid_until: str
    input: int
    output: int
    cache_read: int
    cache_write_5m: int
    cache_write_1h: int
    cache_write_30m: int = 0

    def current(self) -> bool:
        expiry = datetime.fromisoformat(self.valid_until.replace("Z", "+00:00"))
        return expiry.tzinfo is not None and datetime.now(UTC) < expiry

    def snapshot(self) -> dict:
        return asdict(self)

    def reserve(self, input_bound: int, output_bound: int) -> int:
        # Every input token is reserved at the highest approved category rate.
        maximum = max(
            self.input,
            self.cache_read,
            self.cache_write_5m,
            self.cache_write_1h,
            self.cache_write_30m,
        )
        return (input_bound * maximum + output_bound * self.output + 999_999) // 1_000_000

    def charge(self, usage) -> int:
        uncached = (
            usage.input_tokens
            - usage.cache_read_input_tokens
            - usage.cache_write_5m_input_tokens
            - usage.cache_write_1h_input_tokens
            - usage.cache_write_30m_input_tokens
        )
        if uncached < 0:
            raise ValueError("Overlapping input usage categories")
        total = (
            uncached * self.input
            + usage.output_tokens * self.output
            + usage.cache_read_input_tokens * self.cache_read
            + usage.cache_write_5m_input_tokens * self.cache_write_5m
            + usage.cache_write_1h_input_tokens * self.cache_write_1h
            + usage.cache_write_30m_input_tokens * self.cache_write_30m
        )
        return (total + 999_999) // 1_000_000
