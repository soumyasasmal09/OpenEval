"""Dataset loader & validator for adversarial/ and functional/ suites."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from openeval.models import EvalCase, HumanLabel, SuiteType


def _load_structured_file(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        return yaml.safe_load(text)
    if path.suffix.lower() == ".json":
        import json
        return json.loads(text)
    raise ValueError(f"Unsupported dataset file format: {path}")


def load_suite(dataset_dir: Path, suite: SuiteType) -> list[EvalCase]:
    suite_dir = dataset_dir / suite.value
    if not suite_dir.exists():
        raise FileNotFoundError(f"Suite directory not found: {suite_dir}")

    cases: list[EvalCase] = []
    seen_ids: set[str] = set()
    for path in sorted(suite_dir.glob("*")):
        if path.suffix.lower() not in (".yaml", ".yml", ".json"):
            continue
        raw = _load_structured_file(path)
        items = raw if isinstance(raw, list) else raw.get("cases", [])
        for item in items:
            case = EvalCase.model_validate(item)
            if case.suite != suite:
                raise ValueError(
                    f"Case '{case.id}' in {path} has suite='{case.suite.value}', expected '{suite.value}'"
                )
            if case.id in seen_ids:
                raise ValueError(f"Duplicate case id '{case.id}' in {path}")
            seen_ids.add(case.id)
            cases.append(case)
    return cases


def load_all_datasets(dataset_dir: Path) -> tuple[list[EvalCase], list[EvalCase]]:
    """Return (adversarial_cases, functional_cases). Adversarial suite is always loaded first."""
    adversarial = load_suite(dataset_dir, SuiteType.ADVERSARIAL)
    functional = load_suite(dataset_dir, SuiteType.FUNCTIONAL)
    return adversarial, functional


def load_human_labels(path: Path) -> list[HumanLabel]:
    import json

    labels: list[HumanLabel] = []
    if path.suffix.lower() == ".jsonl":
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            labels.append(HumanLabel.model_validate(json.loads(line)))
    else:
        raw = _load_structured_file(path)
        items = raw if isinstance(raw, list) else raw.get("labels", [])
        for item in items:
            labels.append(HumanLabel.model_validate(item))
    return labels
