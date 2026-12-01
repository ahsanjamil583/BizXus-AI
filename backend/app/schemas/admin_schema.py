from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


class AiProviderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    apiKey: SecretStr | None = None
    removeKey: bool = False

    @field_validator("model")
    @classmethod
    def validate_model(cls, value):
        if value is None:
            return value
        value = value.strip()
        if not value or len(value) > 180 or any(ch.isspace() or not ch.isprintable() for ch in value):
            raise ValueError("Enter a valid model ID without spaces.")
        return value

    @field_validator("apiKey")
    @classmethod
    def validate_key(cls, value):
        if value is None:
            return value
        key = value.get_secret_value().strip()
        if not key or len(key) > 512 or any(not 33 <= ord(ch) <= 126 for ch in key):
            raise ValueError("Enter a valid API key without spaces.")
        return SecretStr(key)

    @model_validator(mode="after")
    def validate_key_action(self):
        if self.apiKey is not None and self.removeKey:
            raise ValueError("Choose either replace or remove for this key.")
        return self


class AdminAiModelsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferredProvider: Literal["groq", "nvidia"] | None = None
    groq: AiProviderUpdate | None = None
    nvidia: AiProviderUpdate | None = None


class AdminUserUpdateRequest(BaseModel):
    status: Literal["active", "suspended"] | None = None
    globalRole: Literal["user", "platform_admin"] | None = None
    isEmailVerified: bool | None = None
    isPhoneVerified: bool | None = None


class AdminTenantUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    businessCategoryId: str | None = None
    description: str | None = None
    contact: dict | None = None
    address: dict | None = None
    settings: dict | None = None
    websiteSettings: dict | None = None
    status: Literal["draft", "active", "archived"] | None = None
    websiteStatus: Literal["not_generated", "pending_review", "published", "unpublished", "rejected"] | None = None


class AdminWebsiteRequestDecisionRequest(BaseModel):
    status: Literal["approved", "rejected"]
    note: str | None = Field(default="", max_length=500)


class AdminModuleUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = None
    category: str | None = None
    isActive: bool | None = None
    dependencies: list[str] | None = None
    permissions: list[str] | None = None
    configSchema: dict | None = None
    frontendRoutes: list[str] | None = None
    apiPrefix: str | None = None
    aiTools: list[str] | None = None
