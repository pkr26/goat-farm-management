"""Response schemas for the operational bucket board."""

from pydantic import BaseModel

from .animals import BucketStr
from .summaries import BucketAnimalOut


class BucketBoardRow(BaseModel):
    bucket: BucketStr
    name: str
    who: str
    exit_rule: str
    daily_kg_per_head: float
    # True when ``daily_kg_per_head`` is the farm's fixed ration for the
    # bucket's adult animals (feeding-02) rather than the seeded default.
    ration_fixed: bool = False
    # A deterministic, bounded tag-order preview. Full profile access remains
    # on the paginated animals page and is independently protected by
    # ``animals.view``.
    animals: list[BucketAnimalOut]
    animals_total: int
    animals_limit: int
    animals_page_path: str
