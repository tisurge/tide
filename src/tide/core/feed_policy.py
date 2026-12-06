"""Refill sizing and bounded worker policy, independent of delivery and generation."""
import re
from tide.core.settings import DEFAULT_STOCK_TARGET

LOW_WATER, REFILL_SIZE = 24, 12
KEEP_ALIVE_WATERMARK = 75
STOCK_CAP = DEFAULT_STOCK_TARGET
MAX_CONTINUATIONS = 3
SHARD_SIZE, GENERATION_CONCURRENCY = 4, 6
# Leave room for partial batches: evidence checks can reject candidates without
# ending productive replenishment. A later run may continue a large shortfall.
# Model-call budgets and empty-wave recovery also bound work.
MAX_REFILL_BATCHES = 24
REQUEST_ID = re.compile(r'[a-zA-Z0-9_-]{1,100}')
BATCH_ID = re.compile(r'batch-[a-f0-9]{24}')
CARD_ID = re.compile(r'idea-[a-f0-9]{24}')


def is_card_seen_or_acted(card):
    if not isinstance(card, dict):
        return False
    return bool(
        card.get('deliveredAt') or card.get('webShownAt')
        or card.get('feedback') or card.get('outcome') or card.get('deferred')
    )


def keep_alive_watermark(target=DEFAULT_STOCK_TARGET):
    """Start desktop --keep-alive replenishment at 75% reserve, long before stock runs low."""
    return max(LOW_WATER, (int(target or DEFAULT_STOCK_TARGET) * 3) // 4)


def validate_request_id(value):
    if value is not None and (not isinstance(value, str) or not REQUEST_ID.fullmatch(value)):
        raise ValueError('Invalid request ID.')
