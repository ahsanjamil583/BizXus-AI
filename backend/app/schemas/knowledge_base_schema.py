from typing import Literal

from pydantic import BaseModel, Field


class KnowledgeTextCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=180)
    content: str = Field(min_length=5, max_length=120000)
    moduleCode: str = "ai_chat"
    tags: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    isActive: bool = True
    audience: Literal["private", "customer"] = "private"


class KnowledgeDocumentUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=180)
    content: str | None = Field(default=None, min_length=5, max_length=120000)
    moduleCode: str | None = None
    tags: list[str] | None = None
    metadata: dict | None = None
    isActive: bool | None = None
    audience: Literal["private", "customer"] | None = None


class KnowledgeDocumentClassificationItem(BaseModel):
    documentId: str = Field(min_length=1, max_length=64)
    audience: Literal["private", "customer"]


class KnowledgeClassificationRequest(BaseModel):
    classifications: list[KnowledgeDocumentClassificationItem] = Field(min_length=1, max_length=100)


class KnowledgeBaseTestQuestionRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    channel: str = "owner_preview"
