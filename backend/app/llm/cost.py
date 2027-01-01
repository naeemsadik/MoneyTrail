"""What a call costs. Dollars per million tokens, from the provider's public price page.

Checked on 1 January 2027. A model that is not listed shows "price missing", never zero.
"""
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Price:
    input: Decimal
    cached: Decimal
    output: Decimal


PRICES: dict[str, Price] = {
    "gpt-5.4-mini": Price(Decimal("0.75"), Decimal("0.075"), Decimal("4.50")),
}


def cost_usd(model: str, input_tokens: int, cached_tokens: int, output_tokens: int) -> Decimal | None:
    price = PRICES.get(model)
    if price is None:
        return None
    fresh = input_tokens - cached_tokens
    return (fresh * price.input + cached_tokens * price.cached + output_tokens * price.output) / 1_000_000
