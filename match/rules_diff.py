"""Claude rules-diff: structured output comparing two cross-venue markets.

Primary path: Anthropic API (`anthropic` package + `ANTHROPIC_API_KEY`).
Fallback path: a deterministic local heuristic that compares token overlap + a few
hand-rolled signals (same resolution source keyword, same strike/threshold regex
extraction, same day-window vs. month-window). The fallback is intentionally crude
but always returns the same shape, so the eval harness can score the engine even
when Claude isn't available.

The structured output (a Pydantic model — kept here in this module so the schema +
the prompt stay in lockstep):

    RulesDiff(
        same_underlying_event: bool
        same_resolution_source: bool
        differences: dict[tuple_literal, str]   # keys are the diff_taxonomy tags
        proposed_grade: Literal["Exact","Near","Correlated"]
        explanation: str
    )

The eval harness scores proposed_grade against `data/matched/template.csv`.
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from common import ANTHROPIC_API_KEY, get_logger

log = get_logger("match.rules_diff")

# shemas ----------------------------------------------------------------------


class RulesDiff(BaseModel):
    same_underlying_event: bool
    same_resolution_source: bool
    differences: dict[str, str] = Field(
        default_factory=dict,
        description="Differences keyed by taxonomy tag from the set "
                    "{source,timing,edge_cases,authority,clientele,strike,threshold}",
    )
    proposed_grade: Literal["Exact", "Near", "Correlated"]
    explanation: str
    encoder: str  # "claude" | "fallback-heuristic"

    def is_exact(self) -> bool:
        return self.proposed_grade == "Exact"

    def taxa(self) -> list[str]:
        return sorted(self.differences.keys())


# Claude path -----------------------------------------------------------------

_CLAUDE_CLIENT = None
_USING_FALLBACK: bool | None = None


def _claude():
    global _CLAUDE_CLIENT, _USING_FALLBACK
    if _USING_FALLBACK is False:
        return _CLAUDE_CLIENT
    if _USING_FALLBACK is True:
        return None
    if not ANTHROPIC_API_KEY:
        _USING_FALLBACK = True
        log.info("ANTHROPIC_API_KEY unset; using fallback rules-diff heuristic.")
        return None
    try:
        import anthropic  # type: ignore
        _CLAUDE_CLIENT = anthropic.Anthropic()
        _USING_FALLBACK = False
        log.info("Anthropic client ready.")
        return _CLAUDE_CLIENT
    except ImportError:
        _USING_FALLBACK = True
        log.warning("anthropic not installed; using fallback rules-diff heuristic. "
                    "Install with .venv/bin/pip install anthropic")
        return None


SYSTEM_PROMPT = """You are a strict cross-venue prediction-market matching engine.
You compare two markets that ostensibly correspond to the same real-world event on
different venues (Kalshi, Polymarket, Hyperliquid HIP-4) and decide whether a divergence
between them is publishable as the same event.

For each pair, return JSON conforming exactly to this schema (no other text):

{
  "same_underlying_event": true|false,
  "same_resolution_source": true|false,
  "differences": { "<tag>": "<one-sentence explanation>", ... },   // tags from this set only:
                  //   source | timing | edge_cases | authority | clientele | strike | threshold
  "proposed_grade": "Exact" | "Near" | "Correlated",
  "explanation": "one short paragraph"
}

Grade definition:
- Exact: same underlying event, same resolution source, same timing window, same edge-case
  handling. Bot will post these without qualifiers. Tune for HIGH precision on Exact —
  propose Exact only when you are confident.
- Near: same underlying event but one of source/timing/edge_cases/authority/strike/threshold
  differs. Bot post will carry a rules-diff warning line.
- Correlated: same topic, structurally different contract. Not bot-posted.

Return ONLY the JSON object. Do not wrap in markdown."""


def diff_markets(market_a: dict, market_b: dict) -> RulesDiff:
    """Compare two markets and return a RulesDiff. Uses Claude when available; otherwise
    the local heuristic. Both venues should already be paginated down to a single market
    row dict with question/rules_text/expiry/resolution_source fields.
    """
    client = _claude()
    if client is None:
        return _fallback_diff(market_a, market_b)
    return _claude_diff(client, market_a, market_b)


def _claude_diff(client: Any, a: dict, b: dict) -> RulesDiff:
    user = _format_prompt(a, b)
    try:
        resp = client.messages.create(
            model="claude-3-5-sonnet-latest",
            max_tokens=600,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user}],
        )
        text = "".join(block.text for block in resp.content if hasattr(block, "text"))
        data = json.loads(text)
        return RulesDiff(**data, encoder="claude")
    except Exception as e:
        log.warning("Claude rules-diff failed (%s); falling back to heuristic for one pair.",
                    e)
        fb = _fallback_diff(a, b)
        return fb.model_copy(update={"explanation": f"[fallback after Claude error: {e}] "
                                                    + fb.explanation})


# Fallback path ---------------------------------------------------------------


def _fallback_diff(a: dict, b: dict) -> RulesDiff:
    """Deterministic local heuristic. Crude but stable — enough for the eval harness
    to score today and for the bot's "do not post if uncertain" posture."""
    qa = (a.get("question") or "").lower()
    qb = (b.get("question") or "").lower()
    ra = (a.get("rules_text") or "").lower()
    rb = (b.get("rules_text") or "").lower()
    ta, tb = _tokens(qa + " " + ra), _tokens(qb + " " + rb)
    if not ta or not tb:
        return RulesDiff(same_underlying_event=False, same_resolution_source=False,
                        differences={}, proposed_grade="Correlated",
                        explanation="empty text on one side",
                        encoder="fallback-heuristic")
    overlap = len(ta & tb) / max(len(ta | tb), 1)

    diffs: dict[str, str] = {}

    src_a = (a.get("resolution_source") or "").lower()
    src_b = (b.get("resolution_source") or "").lower()
    same_source = bool(src_a) and bool(src_b) and (
        src_a == src_b
        or any(w in src_b for w in src_a.split())
        or any(w in src_a for w in src_b.split())
    )
    if src_a and src_b and not same_source:
        diffs["source"] = f"resolution sources differ: {src_a!r} vs {src_b!r}"

    # strike / threshold regex — pull dollar-strike candidates out and compare
    na = _strikes(qa + " " + ra)
    nb = _strikes(qb + " " + rb)
    shared_strikes = set(na) & set(nb)
    if na and nb and not shared_strikes:
        diffs["strike"] = (
            f"no shared dollar thresholds: {sorted(set(na))} vs {sorted(set(nb))}"
        )

    # timing: settlement day-window vs month-window
    exp_a = _parse_iso(a.get("expiry"))
    exp_b = _parse_iso(b.get("expiry"))
    if exp_a and exp_b:
        delta_days = abs((exp_a - exp_b).total_seconds()) / 86400.0
        if delta_days > 7:
            diffs["timing"] = (
                f"settlement windows differ by {delta_days:.1f} days"
            )
            if delta_days > 60:
                diffs["timing"] = (
                    f"settlement windows differ by {delta_days:.0f} days "
                    "— structurally misaligned"
                )

    same_event = overlap > 0.25 or bool(shared_strikes)
    grade: Literal["Exact", "Near", "Correlated"]
    # structurally-misaligned timing (settlement windows >60d apart) is a Correlated
    # signal — markets on the same topic that settle months apart are different contracts.
    structurally_misaligned = "timing" in diffs and "structurally misaligned" in diffs["timing"]
    if same_event and not diffs and same_source:
        grade = "Exact"
    elif same_event and not structurally_misaligned and (len(diffs) <= 2):
        grade = "Near"
    else:
        grade = "Correlated"

    return RulesDiff(
        same_underlying_event=same_event,
        same_resolution_source=same_source,
        differences=diffs,
        proposed_grade=grade,
        explanation=(
            f"heuristic: token-overlap={overlap:.2f}, "
            f"shared_strikes={sorted(shared_strikes)[:3]}, n_diffs={len(diffs)}"
        ),
        encoder="fallback-heuristic",
    )


def _format_prompt(a: dict, b: dict) -> str:
    fields = ("venue", "external_id", "event_ticker", "question", "rules_text",
              "resolution_source", "expiry", "status", "outcome_name", "outcome_description")

    def blob(m: dict) -> str:
        return "\n".join(f"  {f}: {m.get(f, '')!r}" for f in fields if m.get(f) is not None)

    return (
        "Compare these two markets:\n\n"
        f"Market A:\n{blob(a)}\n\n"
        f"Market B:\n{blob(b)}\n\n"
        "Return the JSON only."
    )


_TOK_RE = re.compile(r"[a-z0-9$_]+(?:\.\d+)?")


def _tokens(s: str) -> set[str]:
    return {t for t in _TOK_RE.findall(s.lower()) if len(t) > 1 or t.isdigit()}


_NUM_RE = re.compile(r"(?<![A-Za-z])\$?(\d{2,}(?:\.\d+)?)")

# Strikes are treated as dollar-amount-like thresholds: "$65,000", "above 65000",
# etc. The strict matcher pulls only 4+ digit numbers (prices) plus comma-thousands.
_STRIKE_RE = re.compile(r"(?<![A-Za-z])\$?\s?(\d{1,3}(?:,\d{3})+|\d{4,})(?:\.\d+)?")
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def _numbers(s: str) -> list[str]:
    return _NUM_RE.findall(s)


def _strikes(s: str) -> list[str]:
    """Dollar-strike candidates only: 4+ digit numbers or comma-thousands groups.
    Excludes dates (ISO or otherwise) so $65,000 vs $70,000 surfaces clearly."""
    s_clean = _ISO_DATE_RE.sub("", s)
    out: list[str] = []
    for m in _STRIKE_RE.findall(s_clean):
        normalized = m.replace(",", "")
        if len(normalized) >= 4:
            out.append(normalized)
    return out


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(UTC)
    except (ValueError, TypeError):
        return None