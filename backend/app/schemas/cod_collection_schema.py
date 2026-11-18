from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class CodCollectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    idempotencyKey: str = Field(min_length=16, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    # Owners can omit the amount to collect the full authoritative balance.
    amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2, allow_inf_nan=False)
    riderReference: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=500)
