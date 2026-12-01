from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.smart_order_service import MAX_LINE_QUANTITY  # one definition of the per-line cap


class CartItemCreateRequest(BaseModel):
    """Add one catalog line to the cart.

    The variant fields mirror the ones the order builder already reads back out of the
    cart. Without them a customer who picked "Blue / Large" had that choice silently
    resolved to the default variant at checkout.
    """

    tenantId: str
    itemId: str
    quantity: int = Field(default=1, ge=1, le=MAX_LINE_QUANTITY)
    selectedVariantIndex: int | None = None
    selectedVariantName: str = Field(default="", max_length=120)
    selectedOptions: dict = Field(default_factory=dict)
    variantSku: str = Field(default="", max_length=80)


class FavoriteItemRequest(BaseModel):
    tenantId: str
    itemId: str


class CartItemUpdateRequest(BaseModel):
    quantity: int = Field(ge=1, le=MAX_LINE_QUANTITY)


class CustomerOrderCreateRequest(BaseModel):
    # Orders are built from the cart or the named draft lines. Silently dropping an
    # unknown field would let a client believe it ordered something it did not.
    model_config = ConfigDict(extra="forbid")

    tenantId: str
    cartVersion: str | None = Field(default=None, pattern=r"^[a-f0-9]{24}:(?:initial|[a-f0-9]{24})$")
    checkoutQuote: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    transactionType: str = "auto"
    paymentMethod: str | None = None
    fulfillment: dict = Field(default_factory=dict)
    notes: str = ""
    customFields: dict = Field(default_factory=dict)


class CustomerDraftConfirmRequest(BaseModel):
    # Orders are built from the cart or the named draft lines. Silently dropping an
    # unknown field would let a client believe it ordered something it did not.
    model_config = ConfigDict(extra="forbid")

    conversationId: str | None = None
    contextRevision: int | None = Field(default=None, ge=0)
    draftAttemptId: str | None = Field(default=None, pattern=r"^[a-f0-9]{24}$")
    transactionType: str = "auto"
    paymentMethod: str | None = None
    items: list[dict] = Field(min_length=1)
    fulfillment: dict = Field(default_factory=dict)
    notes: str = ""
    customFields: dict = Field(default_factory=dict)


class CustomerChatMessageRequest(BaseModel):
    messageText: str = Field(min_length=2, max_length=1000)
    conversationId: str | None = None
    contextRevision: int | None = Field(default=None, ge=0)


class MarketplaceChatMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    messageText: str = Field(min_length=2, max_length=1000)
    conversationId: str = Field(min_length=24, max_length=24)
    contextRevision: int = Field(ge=0)


class CustomerChatContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["marketplace", "business", "product"]
    businessSlug: str | None = Field(default=None, min_length=1, max_length=160)
    itemId: str | None = Field(default=None, min_length=1, max_length=24)
    comparisonItemIds: list[str] | None = Field(default=None, max_length=5)
    fromConversationId: str | None = Field(default=None, min_length=1, max_length=24)
    fromRevision: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_scope(self):
        if (self.mode == "marketplace") != (self.businessSlug is None):
            raise ValueError("Business and product contexts require a business slug.")
        if (self.mode == "product") != (self.itemId is not None):
            raise ValueError("Only product context requires an item ID.")
        if self.mode == "marketplace" and self.comparisonItemIds is not None:
            raise ValueError("A business is required for comparison references.")
        if self.fromRevision is not None and not self.fromConversationId:
            raise ValueError("A source conversation is required with a revision.")
        return self


class ChatCheckoutContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversationId: str = Field(min_length=24, max_length=24)
    contextRevision: int = Field(ge=0)


class ChatCartAddRequest(ChatCheckoutContext):
    itemId: str = Field(min_length=24, max_length=24)
    quantity: int = Field(ge=1, le=MAX_LINE_QUANTITY)
    selectedVariantIndex: int | None = Field(default=None, ge=0)
    selectedVariantName: str = Field(default="", max_length=120)
    variantSku: str = Field(default="", max_length=80)
    selectedOptions: dict = Field(default_factory=dict)
    expectedUnitPrice: float = Field(ge=0, allow_inf_nan=False)


class ChatCheckoutReviewRequest(ChatCheckoutContext):
    fulfillment: dict
    paymentMethod: str = Field(min_length=1, max_length=40)
    notes: str = Field(default="", max_length=1000)
    customFields: dict = Field(default_factory=dict)


class ChatCheckoutConfirmRequest(ChatCheckoutContext):
    reviewId: str = Field(min_length=24, max_length=24)
