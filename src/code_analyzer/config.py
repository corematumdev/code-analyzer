"""Configuration loader for code-analyzer.

Loads settings from a TOML file and/or CODE_ANALYZER_* environment variables.
Resolution order (highest priority first):
  1. Environment variables — CODE_ANALYZER_LLM__MODEL, CODE_ANALYZER_GRAPH__BACKEND, …
  2. TOML config file (default: ./config.toml; override with --config flag)
  3. Defaults declared on each model below

All nested config keys map to env vars via double-underscore nesting:
  CODE_ANALYZER_GRAPH__NEO4J__URI=bolt://myserver:7687

See config.toml.example at the repo root for the full reference with comments.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

# ---------------------------------------------------------------------------
# Sub-models (plain BaseModel — composed into AppConfig)
# ---------------------------------------------------------------------------


class AnthropicSettings(BaseModel):
    """Provider-specific settings for AnthropicProvider.

    Lives under ``[llm.anthropic]`` in config.toml.  Pre-refactor configs that
    place these fields at the top level under ``[llm]`` are migrated by
    ``LLMConfig``'s ``model_validator`` (FR-015, T026).
    """

    model: str = "claude-sonnet-4-5"
    max_tokens: int = 4096
    # Name of the env var that holds the Anthropic API key (not the key itself).
    api_key_env: str = "ANTHROPIC_API_KEY"


class LLMConfig(BaseModel):
    """LLM provider selection plus provider-neutral controls.

    The ``provider`` field selects the implementation produced by
    ``build_llm_provider(config)``.  Provider-specific fields live in
    ``[llm.<provider>]`` sub-tables; for Anthropic this is ``anthropic``.

    ``temperature`` is provider-neutral (Constitution Principle V — all
    providers MUST be called with ``temperature=0.0`` for reproducibility).
    It stays at this level, NOT inside ``AnthropicSettings``.

    Legacy configs that place ``model`` / ``max_tokens`` / ``api_key_env``
    at this level are migrated by the ``_migrate_legacy_fields`` validator
    added in T026 (FR-015).
    """

    provider: str = "anthropic"
    # Constitution Principle V: temperature MUST be 0.0 for reproducibility.
    temperature: float = 0.0
    anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)


class Neo4jConfig(BaseModel):
    """Neo4j connection settings."""

    uri: str = "bolt://localhost:7687"
    user: str = "neo4j"
    # Name of the env var that holds the Neo4j password (not the password itself).
    password_env: str = "NEO4J_PASSWORD"  # noqa: S105 — env var name, not a password value
    database: str = "neo4j"


class JgfConfig(BaseModel):
    """JGF (JSON Graph Format) file-based backend settings."""

    output_path: Path = Path("output/graph.jgf.json")


class GraphConfig(BaseModel):
    """Graph backend selection and backend-specific settings."""

    # "neo4j" (default) or "jgf". Constitution Hard Gate II: the pipeline
    # must work identically regardless of which backend is selected.
    backend: str = "neo4j"
    neo4j: Neo4jConfig = Field(default_factory=Neo4jConfig)
    jgf: JgfConfig = Field(default_factory=JgfConfig)


class JqassistantConfig(BaseModel):
    """jQAssistant subprocess and embedded-server settings."""

    # Name of the jQAssistant CLI binary to look up on PATH.
    binary_name: str = "jqassistant.sh"
    # Seconds to wait for the embedded Neo4j Bolt port to accept connections.
    server_start_timeout_seconds: int = 30
    # Per-module scan timeout in seconds.
    scan_timeout_seconds: int = 300
    # Neo4j database name used by the embedded store.
    database: str = "neo4j"


class ScanConfig(BaseModel):
    """Scan-stage timeouts."""

    maven_timeout_seconds: int = 60
    jqassistant: JqassistantConfig = Field(default_factory=JqassistantConfig)


class EnrichmentConfig(BaseModel):
    """Enrichment-stage settings."""

    # Changing prompt_version invalidates all cached MethodSpecs and triggers
    # full re-enrichment on the next run (Hard Gate IV).
    prompt_version: str = "enrichment-v1.0"


class AuditConfig(BaseModel):
    """Audit sampling and threshold settings."""

    ratio: float = 0.10
    warn_threshold: float = 0.90
    fail_threshold: float = 0.80


class SynthesisConfig(BaseModel):
    """Synthesis-stage settings, including adaptive-hierarchy thresholds."""

    prompt_version_class: str = "synthesis-class-v1.0"
    prompt_version_package: str = "synthesis-package-v1.0"
    prompt_version_module: str = "synthesis-module-v1.0"
    prompt_version_subsystem: str = "synthesis-subsystem-v1.0"
    prompt_version_overview: str = "synthesis-overview-v1.0"

    # A module with >= package_threshold classes uses package-level synthesis
    # instead of collapsed class-list synthesis (research.md §12).
    package_threshold: int = 30

    # A project with >= subsystem_threshold non-aggregator modules gets a
    # subsystem summary layer (research.md §7 and §12).
    subsystem_threshold: int = 10

    # Manual overrides for the naming-prefix subsystem heuristic.
    # Keys: Maven coordinate strings ("groupId:artifactId:version").
    # Values: subsystem name strings.
    subsystem_overrides: dict[str, str] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Cost sub-models
# ---------------------------------------------------------------------------


class CostPricing(BaseModel):
    """Anthropic pricing for a specific model (USD per million tokens)."""

    input_per_million: float = 3.00
    output_per_million: float = 15.00


class TokenEstimate(BaseModel):
    """Per-call token estimate used for --dry-run cost projections."""

    input_tokens: int
    output_tokens: int


class SynthesisEstimates(BaseModel):
    """Per-level synthesis token estimates (research.md §9)."""

    model_config = ConfigDict(populate_by_name=True)

    # "class" is a Python keyword so the field is named class_ with an alias.
    class_: TokenEstimate = Field(
        default_factory=lambda: TokenEstimate(input_tokens=1500, output_tokens=600),
        alias="class",
    )
    package: TokenEstimate = Field(
        default_factory=lambda: TokenEstimate(input_tokens=4000, output_tokens=1200),
    )
    module: TokenEstimate = Field(
        default_factory=lambda: TokenEstimate(input_tokens=8000, output_tokens=3000),
    )
    subsystem: TokenEstimate = Field(
        default_factory=lambda: TokenEstimate(input_tokens=12000, output_tokens=4000),
    )
    system_overview: TokenEstimate = Field(
        default_factory=lambda: TokenEstimate(input_tokens=16000, output_tokens=5000),
    )


class CostEstimates(BaseModel):
    """Token estimates for all stages, used by --dry-run cost projections."""

    enrichment: TokenEstimate = Field(
        default_factory=lambda: TokenEstimate(input_tokens=2500, output_tokens=800),
    )
    audit: TokenEstimate = Field(
        default_factory=lambda: TokenEstimate(input_tokens=1500, output_tokens=200),
    )
    synthesis: SynthesisEstimates = Field(default_factory=SynthesisEstimates)


class CostConfig(BaseModel):
    """Pricing table and per-stage token estimates."""

    # Keyed by model name (e.g. "claude-sonnet-4-5") so pricing for multiple
    # models can coexist and be selected at runtime by LLMConfig.model.
    pricing: dict[str, CostPricing] = Field(
        default_factory=lambda: {"claude-sonnet-4-5": CostPricing()},
    )
    estimates: CostEstimates = Field(default_factory=CostEstimates)

    def pricing_for(self, model: str) -> CostPricing:
        """Return pricing for *model*, falling back to the default model entry."""
        if model in self.pricing:
            return self.pricing[model]
        # Fall back to the first defined entry so projections still work even
        # if the config doesn't list the exact model in use.
        if self.pricing:
            return next(iter(self.pricing.values()))
        return CostPricing()


# ---------------------------------------------------------------------------
# Top-level settings class
# ---------------------------------------------------------------------------


class AppConfig(BaseSettings):
    """Top-level configuration. Loaded from TOML file + env vars.

    Do not instantiate directly — use :func:`load_config` instead so that the
    TOML file path is resolved correctly.
    """

    model_config = SettingsConfigDict(
        env_prefix="CODE_ANALYZER_",
        env_nested_delimiter="__",
        # toml_file is not set here; load_config passes it to
        # TomlConfigSettingsSource at instantiation time.
    )

    llm: LLMConfig = Field(default_factory=LLMConfig)
    graph: GraphConfig = Field(default_factory=GraphConfig)
    scan: ScanConfig = Field(default_factory=ScanConfig)
    enrichment: EnrichmentConfig = Field(default_factory=EnrichmentConfig)
    audit: AuditConfig = Field(default_factory=AuditConfig)
    synthesis: SynthesisConfig = Field(default_factory=SynthesisConfig)
    cost: CostConfig = Field(default_factory=CostConfig)


# ---------------------------------------------------------------------------
# Public factory
# ---------------------------------------------------------------------------


def load_config(config_path: Path | None = None) -> AppConfig:
    """Load :class:`AppConfig` from a TOML file and environment variables.

    Args:
        config_path: Path to the TOML config file.  Defaults to
            ``./config.toml``.  If the file does not exist the function
            returns an :class:`AppConfig` built entirely from env vars and
            hard-coded defaults — no error is raised, which lets the tool
            work in environments (CI, Docker) where the file is absent.

    Returns:
        A fully validated :class:`AppConfig` instance.

    Raises:
        pydantic.ValidationError: If a present config file or env var contains
            a value that fails schema validation (e.g. temperature > 1.0).
    """
    toml_file = config_path if config_path is not None else Path("config.toml")

    # Build a local subclass so we can inject the resolved TOML path into the
    # settings source without mutating module-level state.
    class _AppConfig(AppConfig):
        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
            if toml_file.exists():
                sources.append(
                    TomlConfigSettingsSource(settings_cls, toml_file=toml_file)
                )
            return tuple(sources)

    return _AppConfig()


# ---------------------------------------------------------------------------
# Convenience helpers
# ---------------------------------------------------------------------------


def config_from_dict(data: dict[str, Any]) -> AppConfig:
    """Construct an :class:`AppConfig` from a plain dictionary.

    Intended for unit tests that need to supply specific config values
    without touching the filesystem or environment variables.
    """
    return AppConfig.model_validate(data)
