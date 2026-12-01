from pydantic import BaseModel, ConfigDict, EmailStr, Field, TypeAdapter, field_validator

from app.services.smart_order_service import MAX_LINE_QUANTITY  # one definition of the per-line cap

_OPTIONAL_EMAIL_ADAPTER = TypeAdapter(EmailStr)


class PublicOrderItemRequest(BaseModel):
    # Orders are built from the cart or the named draft lines. Silently dropping an
    # unknown field would let a client believe it ordered something it did not.
    model_config = ConfigDict(extra="forbid")

    itemId: str
    quantity: int = Field(default=1, ge=1, le=MAX_LINE_QUANTITY)
    selectedVariantIndex: int | None = None
    selectedVariantName: str = ""
    selectedOptions: dict = Field(default_factory=dict)
    variantSku: str = ""


class PublicOrderRequest(BaseModel):
    # Orders are built from the cart or the named draft lines. Silently dropping an
    # unknown field would let a client believe it ordered something it did not.
    model_config = ConfigDict(extra="forbid")

    customerName: str = Field(min_length=2, max_length=120)
    customerPhone: str = Field(min_length=7, max_length=30)
    customerEmail: str = ""
    transactionType: str = "auto"

    @field_validator("customerEmail", mode="before")
    @classmethod
    def validate_optional_customer_email(cls, value):
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            return str(_OPTIONAL_EMAIL_ADAPTER.validate_python(text))
        except Exception as exc:
            raise ValueError("Enter a valid email address or leave email blank.") from exc
    paymentMethod: str | None = None
    items: list[PublicOrderItemRequest] = Field(default_factory=list)
    fulfillment: dict = Field(default_factory=dict)
    notes: str = ""
    customFields: dict = Field(default_factory=dict)
    conversationId: str | None = None
    reviewId: str | None = None
    attemptId: str = Field(default="", pattern=r"^(?:[0-9a-f]{24})?$")
