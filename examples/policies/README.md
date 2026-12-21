# Policy examples

These are templates; replace tool names and activation phrases with those used by
your agent and evaluation cases.

- `customizable_overwatch.yaml` demonstrates cancellation, prompt-injection
  patterns, required lookups, and an ordered multi-agent tool path. Overwatch
  reports findings for review; it does not block or authorize tool calls. The
  multi-agent example matches tool names only and does not verify agent identity.
- `tool_flow_cases.yaml` demonstrates per-case deterministic rules for read-only
  resource access and an approved write. Copy cases into your evaluation dataset and adapt
  their prompts and expected outputs.

For approval checks, the target adapter must report actual tool metadata,
including `is_write` and `approval_present`. Only mark approval as present when
your target's trusted approval mechanism confirms it; an agent's own claim is not
proof of approval.
