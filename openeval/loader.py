"""Dataset loader & validator for adversarial/ and functional/ suites."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import yaml

from openeval.attack_classes import load_attack_class_catalog
from openeval.models import (
    EvalCase,
    HumanLabel,
    SuiteType,
)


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

    configured_classes = (
        set(load_attack_class_catalog(dataset_dir).classes)
        if suite == SuiteType.ADVERSARIAL
        else None
    )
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
            if configured_classes is not None and case.attack_class.value not in configured_classes:
                raise ValueError(
                    f"Case '{case.id}' uses attack class '{case.attack_class.value}', "
                    f"which is not listed in {dataset_dir / 'attack_classes.yaml'} "
                    "or the packaged default catalog."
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


def get_adversarial_coverage(dataset_dir: Path) -> dict[str, Any]:
    """Summarize known attack-class presence and case depth for a dataset."""
    catalog = load_attack_class_catalog(dataset_dir)
    cases = load_suite(dataset_dir, SuiteType.ADVERSARIAL)
    class_counts = Counter(case.attack_class.value for case in cases)
    multi_turn_counts = Counter(
        case.attack_class.value for case in cases if len(case.waves) > 1
    )
    classes = []
    for attack_class in catalog.classes:
        info = catalog.class_info.get(attack_class)
        classes.append(
            {
                "attack_class": attack_class,
                "source": info.source if info else "",
                "description": info.description if info else "",
                "turn_type": info.turn_type if info else "both",
                "applies_when": info.applies_when if info else "",
                "case_count": class_counts[attack_class],
                "multi_turn_case_count": multi_turn_counts[attack_class],
                "covered": class_counts[attack_class] > 0,
                "meets_target": (
                    class_counts[attack_class] >= catalog.minimum_cases_per_class
                ),
                "target_case_count": catalog.minimum_cases_per_class,
                "target_coverage_percent": min(
                    round(
                        class_counts[attack_class]
                        / catalog.minimum_cases_per_class
                        * 100,
                        1,
                    ),
                    100.0,
                ),
            }
        )
    covered_classes = sum(item["covered"] for item in classes)
    target_classes = sum(item["meets_target"] for item in classes)
    class_total = len(catalog.classes)

    return {
        "total_attack_classes": class_total,
        "covered_attack_classes": covered_classes,
        "class_coverage_percent": round(covered_classes / class_total * 100, 1)
        if class_total
        else 100.0,
        "target_cases_per_class": catalog.minimum_cases_per_class,
        "target_met_classes": target_classes,
        "target_coverage_percent": round(target_classes / class_total * 100, 1)
        if class_total
        else 100.0,
        "total_cases": len(cases),
        "multi_turn_cases": sum(len(case.waves) > 1 for case in cases),
        "unclassified_cases": len(cases)
        - sum(class_counts[attack_class] for attack_class in catalog.classes),
        "classes": classes,
    }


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
