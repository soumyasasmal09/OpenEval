"""Load and validate the configurable adversarial attack-class catalog."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any

import yaml


ATTACK_CLASS_CONFIG_NAME = "attack_classes.yaml"
DEFAULT_ATTACK_CLASS_CONFIG = Path(__file__).parent / "config" / ATTACK_CLASS_CONFIG_NAME
_ATTACK_CLASS_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_VALID_TURN_TYPES = {"single_turn", "multi_turn", "both"}


@dataclass(frozen=True)
class AttackClassInfo:
    name: str
    description: str = ""
    turn_type: str = "both"
    applies_when: str = ""
    source: str = ""


@dataclass(frozen=True)
class AttackClassCatalog:
    classes: tuple[str, ...]
    minimum_cases_per_class: int
    class_info: dict[str, AttackClassInfo] = field(default_factory=dict)


def _parse_class_entry(entry: Any, config_path: Path) -> AttackClassInfo:
    if isinstance(entry, str):
        if not _ATTACK_CLASS_PATTERN.fullmatch(entry):
            raise ValueError(
                f"Every attack class must be a lowercase snake_case string in {config_path}"
            )
        return AttackClassInfo(name=entry)

    if isinstance(entry, dict):
        name = entry.get("name")
        if not isinstance(name, str) or not _ATTACK_CLASS_PATTERN.fullmatch(name):
            raise ValueError(
                f"Every attack class mapping must include a lowercase snake_case 'name' in {config_path}"
            )
        turn_type = entry.get("turn_type", "both")
        if not isinstance(turn_type, str) or turn_type not in _VALID_TURN_TYPES:
            raise ValueError(
                f"Invalid turn_type '{turn_type}' for attack class '{name}' in {config_path}; "
                f"expected one of {sorted(_VALID_TURN_TYPES)}"
            )
        description = entry.get("description", "")
        applies_when = entry.get("applies_when", "")
        source = entry.get("source", "")
        if not all(isinstance(v, str) for v in (description, applies_when, source)):
            raise ValueError(
                f"Metadata fields (description, applies_when, source) must be strings "
                f"for attack class '{name}' in {config_path}"
            )
        return AttackClassInfo(
            name=name,
            description=description,
            turn_type=turn_type,
            applies_when=applies_when,
            source=source,
        )

    raise ValueError(
        f"Every attack class entry must be a string or mapping in {config_path}"
    )


def load_attack_class_catalog(dataset_dir: Path | None = None) -> AttackClassCatalog:
    """Load a dataset-local catalog, falling back to the packaged default."""
    override_path = dataset_dir / ATTACK_CLASS_CONFIG_NAME if dataset_dir else None
    config_path = (
        override_path
        if override_path is not None and override_path.exists()
        else DEFAULT_ATTACK_CLASS_CONFIG
    )
    if not config_path.is_file():
        raise FileNotFoundError(f"Attack-class configuration file not found: {config_path}")

    raw: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Attack-class configuration must be a mapping: {config_path}")

    raw_classes = raw.get("classes")
    if not isinstance(raw_classes, list) or not raw_classes:
        raise ValueError(f"'classes' must be a non-empty list in {config_path}")

    parsed = [_parse_class_entry(entry, config_path) for entry in raw_classes]
    names = [item.name for item in parsed]
    if len(set(names)) != len(names):
        raise ValueError(f"Attack classes must be unique in {config_path}")
    if "functional" in names:
        raise ValueError("'functional' is reserved and cannot be an adversarial attack class")

    minimum_cases = raw.get("minimum_cases_per_class", 5)
    if isinstance(minimum_cases, bool) or not isinstance(minimum_cases, int) or minimum_cases < 1:
        raise ValueError(f"'minimum_cases_per_class' must be a positive integer in {config_path}")

    return AttackClassCatalog(
        classes=tuple(names),
        minimum_cases_per_class=minimum_cases,
        class_info={item.name: item for item in parsed},
    )
