from __future__ import annotations

from enum import StrEnum


class CampaignGoal(StrEnum):
    """The commercial outcome the decision engine should prioritise."""

    AUTO = "auto"
    MAXIMIZE_PROFIT = "maximize_profit"
    MOVE_OVERSTOCK = "move_overstock"
    REVIVE_SLOW_SELLERS = "revive_slow_sellers"
    PROMOTE_FAST_SELLERS = "promote_fast_sellers"
    HOLIDAY_CAMPAIGN = "holiday_campaign"
    NEW_ARRIVAL = "new_arrival"
