from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from app.schemas.profile_schema import StrictRequest


class BusinessDetails(StrictRequest):
    openingHours: str = Field(default="", max_length=1000)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    website: HttpUrl | None = None
    facebook: HttpUrl | None = None
    instagram: HttpUrl | None = None
    fulfillmentTypes: list[str] | None = Field(default=None, max_length=3)


class TenantCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=2, max_length=120)
    businessCategoryId: str | None = None
    description: str = ""
    contact: dict = Field(default_factory=dict)
    address: dict = Field(default_factory=dict)
    settings: dict = Field(default_factory=dict)


class TenantUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=2, max_length=120)
    businessCategoryId: str | None = None
    description: str | None = None
    contact: dict | None = None
    address: dict | None = None
    settings: dict | None = None
    websiteSettings: dict | None = None
    businessDetails: BusinessDetails | None = None
