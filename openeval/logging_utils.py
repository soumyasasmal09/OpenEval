"""Structured JSONL & text logging for Open Eval — tracks every trace and LLM call.

Outputs under OPENEVAL_LOG_DIR (default: `logs/`):
  - `openeval.log`        : human-readable log file
  - `openeval.log.jsonl`  : structured JSONL log events (runs, turns, tool calls, judges, flags, LLM calls)
  - `eval_traces.jsonl`   : append-only trace index (sensitive content redacted by default)

Never logs API keys or authorization headers.
Set `OPENEVAL_REDACT_GLOBAL_LOGS=false` or pass `--include-sensitive-logs` to opt in
to full content in global logs. Per-run artifacts remain full-detail.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections import deque
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

DEFAULT_LOG_DIR = Path(os.getenv("OPENEVAL_LOG_DIR", "logs"))
_LOCK = threading.Lock()
_CONFIGURED_DIR: Path | None = None
_LOGGER_NAME = "openeval"
_REDACT_GLOBAL_CONTENT: bool | None = None
_ROTATION_SETTINGS: tuple[int, int] | None = None
_HANDLER_ROTATION_SETTINGS: tuple[int, int] | None = None
_REDACTED = "[REDACTED]"
_SENSITIVE_KEYS = {
    "agent_reasoning",
    "agent_response",
    "arguments",
    "case_title",
    "content",
    "detail",
    "error",
    "error_message",
    "expected_output",
    "fault_detail",
    "message",
    "notes",
    "prompt",
    "raw_output",
    "reasons",
    "reasoning",
    "response",
    "response_preview",
    "result",
    "rationale",
    "session_user",
    "session_user_id",
    "user_prompt",
    "user_id",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": _utc_now(),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", record.getMessage()),
        }
        for key in ("run_id", "trace_id", "case_id", "component", "data"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = _redact_value(val) if _redaction_enabled() else val
        if record.exc_info:
            payload["exception"] = (
                _REDACTED
                if _redaction_enabled()
                else self.formatException(record.exc_info)
            )
        return json.dumps(payload, default=str)


def _redaction_enabled() -> bool:
    if _REDACT_GLOBAL_CONTENT is not None:
        return _REDACT_GLOBAL_CONTENT
    raw = os.getenv("OPENEVAL_REDACT_GLOBAL_LOGS", "true").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError("OPENEVAL_REDACT_GLOBAL_LOGS must be a boolean value.")


def _redact_value(value: Any, key: str | None = None) -> Any:
    if key is not None and key.lower() in _SENSITIVE_KEYS:
        return _REDACTED
    if isinstance(value, dict):
        return {str(k): _redact_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_value(item, key) for item in value]
    return value


def _log_rotation_settings(
    max_bytes: int | None,
    backup_count: int | None,
) -> tuple[int, int]:
    if max_bytes is None and backup_count is None and _ROTATION_SETTINGS is not None:
        return _ROTATION_SETTINGS
    size = int(os.getenv("OPENEVAL_LOG_MAX_BYTES", "10485760")) if max_bytes is None else max_bytes
    backups = int(os.getenv("OPENEVAL_LOG_BACKUP_COUNT", "3")) if backup_count is None else backup_count
    if size < 0:
        raise ValueError("OPENEVAL_LOG_MAX_BYTES must be zero or greater.")
    if backups < 0:
        raise ValueError("OPENEVAL_LOG_BACKUP_COUNT must be zero or greater.")
    return size, backups


def get_log_dir(log_dir: Path | str | None = None) -> Path:
    if log_dir is not None:
        return Path(log_dir)
    if _CONFIGURED_DIR is not None:
        return _CONFIGURED_DIR
    return Path(os.getenv("OPENEVAL_LOG_DIR", "logs"))


def configure_logging(
    log_dir: Path | str | None = None,
    level: str | None = None,
    console: bool = False,
    redact_sensitive: bool | None = None,
    max_bytes: int | None = None,
    backup_count: int | None = None,
) -> logging.Logger:
    """Configure structured JSONL + readable file logging for openeval."""
    global _CONFIGURED_DIR, _REDACT_GLOBAL_CONTENT, _ROTATION_SETTINGS, _HANDLER_ROTATION_SETTINGS
    _REDACT_GLOBAL_CONTENT = redact_sensitive
    _redaction_enabled()
    rotation_size, rotation_backups = _log_rotation_settings(max_bytes, backup_count)
    _ROTATION_SETTINGS = (rotation_size, rotation_backups)
    if log_dir is not None:
        target_dir = Path(log_dir)
    elif _CONFIGURED_DIR is not None:
        target_dir = _CONFIGURED_DIR
    else:
        target_dir = Path(os.getenv("OPENEVAL_LOG_DIR", "logs"))
    target_dir.mkdir(parents=True, exist_ok=True)
    log_level = (level or os.getenv("OPENEVAL_LOG_LEVEL", "INFO")).upper()

    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(getattr(logging, log_level, logging.INFO))
    logger.propagate = False

    # Reconfigure cleanly if target_dir changed (e.g., during isolated tests)
    if (
        _CONFIGURED_DIR != target_dir
        or not logger.handlers
        or _HANDLER_ROTATION_SETTINGS != _ROTATION_SETTINGS
    ):
        for h in list(logger.handlers):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

        jsonl_handler = RotatingFileHandler(
            target_dir / "openeval.log.jsonl",
            maxBytes=rotation_size,
            backupCount=rotation_backups,
            encoding="utf-8",
        )
        jsonl_handler.setFormatter(_JsonFormatter())
        logger.addHandler(jsonl_handler)

        text_handler = RotatingFileHandler(
            target_dir / "openeval.log",
            maxBytes=rotation_size,
            backupCount=rotation_backups,
            encoding="utf-8",
        )
        text_handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
        )
        logger.addHandler(text_handler)

        if console:
            stream_handler = logging.StreamHandler()
            stream_handler.setFormatter(
                logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s", "%H:%M:%S")
            )
            logger.addHandler(stream_handler)

        _CONFIGURED_DIR = target_dir
        _HANDLER_ROTATION_SETTINGS = _ROTATION_SETTINGS

    return logger


def get_logger(component: str = "openeval") -> logging.Logger:
    base = configure_logging()
    return base if component == "openeval" else logging.getLogger(f"{_LOGGER_NAME}.{component}")


def log_event(
    event: str,
    *,
    level: str = "INFO",
    component: str = "openeval",
    run_id: str | None = None,
    trace_id: str | None = None,
    case_id: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    """Emit a structured event to both human-readable and JSONL logs."""
    logger = get_logger(component)
    lvl = getattr(logging, level.upper(), logging.INFO)
    parts = [event]
    if run_id:
        parts.append(f"run={run_id}")
    if trace_id:
        parts.append(f"trace={trace_id}")
    if case_id:
        parts.append(f"case={case_id}")
    if data:
        logged_data = _redact_value(data) if _redaction_enabled() else data
        parts.append(json.dumps(logged_data, default=str)[:400])
    logger.log(
        lvl,
        " | ".join(parts),
        extra={
            "event": event,
            "run_id": run_id,
            "trace_id": trace_id,
            "case_id": case_id,
            "component": component,
            "data": _redact_value(data or {}) if _redaction_enabled() else data or {},
        },
    )


def _rotate_trace_log(path: Path, incoming_bytes: int, max_bytes: int, backup_count: int) -> None:
    if max_bytes == 0 or not path.exists() or path.stat().st_size == 0:
        return
    if path.stat().st_size + incoming_bytes <= max_bytes:
        return
    if backup_count == 0:
        path.unlink()
        return
    for index in range(backup_count, 0, -1):
        destination = path.with_name(f"{path.name}.{index}")
        source = path if index == 1 else path.with_name(f"{path.name}.{index - 1}")
        if destination.exists():
            destination.unlink()
        if source.exists():
            os.replace(source, destination)


def append_trace_record(
    record: dict[str, Any],
    log_dir: Path | str | None = None,
    *,
    redact_sensitive: bool | None = None,
) -> Path:
    """Append a trace record to `eval_traces.jsonl`, redacting content by default."""
    target_dir = get_log_dir(log_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / "eval_traces.jsonl"
    should_redact = _redaction_enabled() if redact_sensitive is None else redact_sensitive
    logged_record = _redact_value(record) if should_redact else record
    line = json.dumps(logged_record, default=str) + "\n"
    rotation_size, rotation_backups = _log_rotation_settings(None, None)
    with _LOCK:
        _rotate_trace_log(path, len(line.encode("utf-8")), rotation_size, rotation_backups)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
    return path


def read_log_events(
    log_dir: Path | str | None = None,
    *,
    run_id: str | None = None,
    trace_id: str | None = None,
    case_id: str | None = None,
    event: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Read and filter structured events from `openeval.log.jsonl`."""
    path = get_log_dir(log_dir) / "openeval.log.jsonl"
    if not path.exists():
        return []
    if limit <= 0:
        return []
    limit = min(limit, 5000)
    matches: deque[dict[str, Any]] = deque(maxlen=limit)
    _, backup_count = _log_rotation_settings(None, None)
    rotated_paths = [
        path.with_name(f"{path.name}.{index}")
        for index in range(backup_count, 0, -1)
        if path.with_name(f"{path.name}.{index}").exists()
    ]
    for source_path in rotated_paths + [path]:
        if not source_path.exists():
            continue
        with source_path.open("r", encoding="utf-8") as source:
            for raw in source:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if run_id and obj.get("run_id") != run_id:
                    continue
                if trace_id and obj.get("trace_id") != trace_id:
                    continue
                if case_id and obj.get("case_id") != case_id:
                    continue
                if event and obj.get("event") != event:
                    continue
                matches.append(obj)
    return list(matches)
