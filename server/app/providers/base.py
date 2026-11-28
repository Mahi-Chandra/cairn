"""Provider protocol, structured output schemas, and provider exceptions."""

from typing import Literal, Protocol

from pydantic import BaseModel, Field

FactKind = Literal["stable", "recent"]
JudgeVerdict = Literal["duplicate", "contradicts", "unrelated"]
EmbedTask = Literal["search_document", "search_query"]


class ExtractedFact(BaseModel):
    """A single atomic fact extracted from caller-supplied text."""

    fact: str = Field(min_length=1)
    kind: FactKind = "stable"
    is_instruction: bool = False


class ExtractionResponse(BaseModel):
    """Structured extraction payload returned by an LLM provider."""

    facts: list[ExtractedFact]


class JudgeResponse(BaseModel):
    """Structured contradiction-judgement payload returned by an LLM provider."""

    verdict: JudgeVerdict


class ProviderError(Exception):
    """Base exception raised by LLM provider implementations."""

    code: str
    message: str

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class LLMUnavailableError(ProviderError):
    """Raised when the backing LLM or embedding service cannot be reached."""

    code: str = "llm_unavailable"

    def __init__(self, message: str = "LLM provider is unavailable.") -> None:
        super().__init__(self.code, message)


class ExtractionFailedError(ProviderError):
    """Raised when an LLM response cannot be parsed or fails schema validation."""

    code: str = "extraction_failed"

    def __init__(self, message: str = "Fact extraction failed.") -> None:
        super().__init__(self.code, message)


class LLMProvider(Protocol):
    """Protocol for embedding, fact extraction, and contradiction judgement."""

    def embed(
        self,
        texts: list[str],
        *,
        task: EmbedTask | None = None,
    ) -> list[list[float]]:
        """Return one L2-normalized embedding vector per input text."""
        ...

    def extract(self, text: str) -> list[ExtractedFact]:
        """Extract atomic facts from input text."""
        ...

    def judge(self, new_fact: str, existing_fact: str) -> JudgeVerdict:
        """Judge whether a new fact duplicates, contradicts, or is unrelated to an existing one."""
        ...
