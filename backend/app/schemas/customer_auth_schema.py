from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.schemas.profile_schema import DeliveryAddress

from app.core.password_policy import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH


class CustomerRegisterRequest(BaseModel):
    fullName: str = Field(min_length=2, max_length=120)
    email: EmailStr
    code: str = Field(min_length=6, max_length=6)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)


class CustomerProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str | None = Field(default=None, max_length=30)
    defaultAddress: DeliveryAddress = Field(default_factory=DeliveryAddress)
    savedAddresses: list[DeliveryAddress] = Field(default_factory=list, max_length=20)
    preferences: dict = Field(default_factory=dict)
