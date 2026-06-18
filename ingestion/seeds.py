"""Parse config/seeds.yaml into typed objects."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from ingestion.crawler import normalize_url

VALID_SCOPES = {"prefix", "page"}
VALID_DOC_TYPES = {"docs", "pricing", "changelog", "blog", "comparison", "research", "use-cases", "help"}


@dataclass(frozen=True)
class Seed:
    url: str
    tool_name: str | None
    doc_type: str
    scope: str


@dataclass(frozen=True)
class SeedsConfig:
    seeds: list[Seed]
    exclude_patterns: list[str]


def _build_seed(raw: dict, tool_name: str | None) -> Seed:
    for key in ("url", "doc_type", "scope"):
        if key not in raw:
            raise ValueError(
                f"seed entry missing required key '{key}': {raw!r}"
            )

    scope = raw["scope"]
    if scope not in VALID_SCOPES:
        raise ValueError(
            f"invalid scope '{scope}' for url {raw['url']!r}; "
            f"expected one of {sorted(VALID_SCOPES)}"
        )

    doc_type = raw["doc_type"]
    if doc_type not in VALID_DOC_TYPES:
        raise ValueError(
            f"invalid doc_type '{doc_type}' for url {raw['url']!r}; "
            f"expected one of {sorted(VALID_DOC_TYPES)}"
        )

    return Seed(
        url=normalize_url(raw["url"]),
        tool_name=tool_name,
        doc_type=doc_type,
        scope=scope,
    )


def load_seeds_config(path: str = "config/seeds.yaml") -> SeedsConfig:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

    seeds: list[Seed] = []

    tools = data.get("tools") or {}
    for tool_name, tool_data in tools.items():
        for raw_seed in (tool_data or {}).get("seeds", []) or []:
            seeds.append(_build_seed(raw_seed, tool_name=tool_name))

    for raw_seed in data.get("comparison_articles") or []:
        seeds.append(_build_seed(raw_seed, tool_name=None))

    exclude_patterns = list(data.get("exclude_patterns") or [])

    return SeedsConfig(seeds=seeds, exclude_patterns=exclude_patterns)
