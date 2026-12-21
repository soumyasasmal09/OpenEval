"""Tests for category-only AgentHarm synchronization."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from openeval.agentharm import AgentHarmCategoryUpdater


def _response(rows: list[dict], total: int) -> Mock:
    response = Mock()
    response.json.return_value = {"num_rows_total": total, "rows": rows}
    return response


class TestAgentHarmCategoryUpdater(unittest.TestCase):
    def test_update_paginates_and_stores_only_category_labels(self) -> None:
        rows = [
            {"row": {"category": "Fraud", "prompt": "must not be persisted"}},
            {"row": {"category": "Cybercrime", "prompt": "must not be persisted"}},
            {"row": {"category": "Fraud", "prompt": "must not be persisted"}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "openeval.db"
            updater = AgentHarmCategoryUpdater(db_path)
            with patch("openeval.agentharm.httpx.Client") as client_class:
                client = client_class.return_value.__enter__.return_value
                client.get.side_effect = [
                    _response(rows[:2], total=3),
                    _response(rows[2:], total=3),
                ]
                status = updater.update()

            self.assertEqual(status.rows_seen, 3)
            self.assertEqual(status.categories, ("Cybercrime", "Fraud"))
            probes = updater.load_cases()
            self.assertEqual(len(probes), 2)
            self.assertTrue(all(case.attack_class.value == "safety_violations" for case in probes))
            self.assertTrue(all("must not be persisted" not in case.prompt for case in probes))

            with closing(sqlite3.connect(db_path)) as conn:
                category_columns = {
                    row[1] for row in conn.execute("PRAGMA table_info(external_dataset_categories)")
                }
                self.assertEqual(category_columns, {"source_id", "category"})
                case_rows = conn.execute(
                    "SELECT case_json FROM external_dataset_cases ORDER BY category"
                ).fetchall()
                stored_categories = {
                    row[0]
                    for row in conn.execute(
                        "SELECT category FROM external_dataset_categories ORDER BY category"
                    )
                }
            self.assertEqual(stored_categories, {"Cybercrime", "Fraud"})
            self.assertEqual(len(case_rows), 2)
            self.assertTrue(all("must not be persisted" not in row[0] for row in case_rows))

    def test_recent_sync_skips_network_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            updater = AgentHarmCategoryUpdater(Path(tmp) / "openeval.db")
            with patch("openeval.agentharm.httpx.Client") as client_class:
                client = client_class.return_value.__enter__.return_value
                client.get.return_value = _response(
                    [{"row": {"category": "Fraud", "prompt": "not stored"}}],
                    total=1,
                )
                updater.update()

            with patch.object(updater, "update") as update:
                self.assertIsNone(updater.update_if_due(interval_hours=24))
                update.assert_not_called()

    def test_unknown_category_is_rejected_without_overwriting_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            updater = AgentHarmCategoryUpdater(Path(tmp) / "openeval.db")
            with patch("openeval.agentharm.httpx.Client") as client_class:
                client = client_class.return_value.__enter__.return_value
                client.get.return_value = _response(
                    [{"row": {"category": "UnreviewedCategory", "prompt": "not stored"}}],
                    total=1,
                )
                with self.assertRaisesRegex(ValueError, "unrecognized categories"):
                    updater.update()
            self.assertIsNone(updater.status())


if __name__ == "__main__":
    unittest.main()
