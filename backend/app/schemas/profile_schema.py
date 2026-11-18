from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonalProfileRequest(StrictRequest):
    fullName: str = Field(min_length=2, max_length=120)
    phone: str = Field(default="", max_length=30)

    @field_validator("fullName", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class EmailChangeRequest(StrictRequest):
    email: EmailStr
    currentPassword: str = Field(min_length=1, max_length=128)


class EmailChangeConfirmRequest(StrictRequest):
    challengeId: str = Field(min_length=32, max_length=32)
    code: str = Field(pattern=r"^\d{6}$")


class DeliveryAddress(StrictRequest):
    label: str = Field(default="", max_length=50)
    line1: str = Field(default="", max_length=300)
    city: str = Field(default="", max_length=100)
    province: str = Field(default="", max_length=100)
    country: str = Field(default="Pakistan", max_length=100)


class IdentityDecisionRequest(StrictRequest):
    requestId: str = Field(min_length=32, max_length=32)
    status: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=500)
