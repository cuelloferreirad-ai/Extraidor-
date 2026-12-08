from typing import Any
from pydantic import BaseModel, Field


class SourceReference(BaseModel):
    page: int
    element_id: str | None = None
    label: str | None = None


class ChunkRecord(BaseModel):
    chunk_id: str
    document_id: str
    document_name: str
    headings: list[str] = Field(default_factory=list)
    section: str | None = None
    pages: list[int] = Field(default_factory=list)
    original_text: str
    contextualized_text: str
    token_count: int
    character_count: int
    source_references: list[SourceReference] = Field(default_factory=list)
    content_hash: str
    validation_status: str = "pending"
    metadata: dict[str, Any] = Field(default_factory=dict)


class PageRecord(BaseModel):
    page: int
    docling_text: str = ""
    pymupdf_text: str = ""
    similarity: float | None = None
    has_content: bool = False
    status: str = "ok"
    warnings: list[str] = Field(default_factory=list)


class QualityMetric(BaseModel):
    name: str
    score: float | None
    weight: float
    details: str = ""
    warnings: list[str] = Field(default_factory=list)
