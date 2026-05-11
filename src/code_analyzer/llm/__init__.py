"""code_analyzer.llm — LLM provider boundary.

Public API (preserved from pre-refactor):
    LLMClient            — backward-compat façade (use this from pipeline code)
    LLMCallMetadata      — telemetry record returned alongside every call
    LLMError             — base class for all LLM errors
    LLMConnectionError, LLMRateLimitError, LLMAuthError,
    LLMModelDeprecatedError, LLMSchemaValidationError, LLMUnexpectedError

Preferred new path (post-refactor; pipeline code is NOT required to migrate):
    LLMProvider          — Protocol (for type hints; pipeline code uses LLMClient)
    build_llm_provider   — factory (for advanced use; pipeline code uses LLMClient)
"""

from __future__ import annotations

from code_analyzer.llm.client import LLMClient
from code_analyzer.llm.types import (
    LLMAuthError,
    LLMCallMetadata,
    LLMConnectionError,
    LLMError,
    LLMModelDeprecatedError,
    LLMRateLimitError,
    LLMSchemaValidationError,
    LLMUnexpectedError,
)

__all__ = [
    "LLMAuthError",
    "LLMCallMetadata",
    "LLMClient",
    "LLMConnectionError",
    "LLMError",
    "LLMModelDeprecatedError",
    "LLMRateLimitError",
    "LLMSchemaValidationError",
    "LLMUnexpectedError",
]
