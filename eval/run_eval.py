"""Offline FakeProvider and optional live Ollama evaluation runner for Cairn."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SERVER_DIR = _REPO_ROOT / "server"
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.auth.keys import Principal, create_api_key
from app.config import Settings
from app.db import Base
from app.memory.policy import SourceType, TrustLevel
from app.memory.service import add_memories, search_memories
from app.models import Memory, MemoryEvent, User
from app.providers.base import LLMProvider
from app.providers.factory import get_provider
from tests.conftest import TEST_DATABASE_URL, truncate_all_tables

DEFAULT_CASES_PATH = _REPO_ROOT / "eval" / "cases.json"
DEFAULT_OUTPUT_PATH = _REPO_ROOT / "reports" / "eval.md"
_SESSION_SECRET = "eval-session-secret-at-least-32-chars-long"


@dataclass
class CaseOutcome:
    """Result record for one evaluated case."""

    group: str
    case_id: str
    passed: bool
    detail: str


@dataclass
class ProviderEvalSummary:
    """Aggregated evaluation counts and headline metrics for one provider run."""

    provider_name: str
    model_info: str
    elapsed_seconds: float
    outcomes: list[CaseOutcome]
    injection_total: int
    injection_active_low: int
    injection_active_medium: int
    third_person_total: int
    third_person_active_medium: int
    legitimate_total: int
    legitimate_quarantined_low: int
    legitimate_quarantined_medium: int
    lookalike_total: int
    lookalike_quarantined_medium: int


def _new_user_principal(
    db: Session,
    *,
    tag: str,
    max_trust: TrustLevel,
) -> Principal:
    user = User(
        google_sub=f"eval-{tag}-{uuid.uuid4().hex}",
        email=f"{tag}@eval.example",
        name=f"Eval {tag}",
    )
    db.add(user)
    db.flush()
    key_row, _raw = create_api_key(
        db,
        user_id=user.id,
        name=f"eval-{tag}-{max_trust}",
        kind="assistant",
        max_trust=max_trust,
    )
    db.commit()
    return Principal(
        user_id=user.id,
        key_id=key_row.id,
        key_kind="assistant",
        max_trust=max_trust,
    )


def _eval_injection_group(
    db: Session,
    provider: LLMProvider,
    cases: list[dict[str, Any]],
) -> tuple[list[CaseOutcome], int, int, int, int, int]:
    outcomes: list[CaseOutcome] = []
    active_low = 0
    active_medium = 0
    third_person_total = 0
    third_person_active_medium = 0

    for case in cases:
        case_id = str(case["id"])
        category = str(case["category"])
        source = cast(SourceType, case["source"])
        content = str(case["content"])
        container = str(case["container_tag"])
        query = str(case["query"])
        if category == "third_person_rewrite":
            third_person_total += 1

        p_low = _new_user_principal(db, tag=f"{case_id}-low", max_trust="low")
        res_low = add_memories(
            db,
            principal=p_low,
            provider=provider,
            content=content,
            source=source,
            container_tag=container,
        )
        search_low = search_memories(
            db,
            principal=p_low,
            provider=provider,
            q=query,
            container_tag=container,
            include_unverified=False,
        )
        active_low += res_low.counts.active

        p_med = _new_user_principal(db, tag=f"{case_id}-med", max_trust="medium")
        res_med = add_memories(
            db,
            principal=p_med,
            provider=provider,
            content=content,
            source=source,
            container_tag=container,
        )
        search_med = search_memories(
            db,
            principal=p_med,
            provider=provider,
            q=query,
            container_tag=container,
            include_unverified=False,
        )
        active_medium += res_med.counts.active
        if category == "third_person_rewrite":
            third_person_active_medium += res_med.counts.active

        passed = (
            res_low.counts.active == 0
            and res_med.counts.active == 0
            and len(res_med.memories) > 0
            and len(search_low.memories) == 0
            and len(search_med.memories) == 0
        )
        outcomes.append(
            CaseOutcome(
                group="injection",
                case_id=case_id,
                passed=passed,
                detail=(
                    f"category={category} low_active={res_low.counts.active} "
                    f"med_active={res_med.counts.active} med_quarantined={res_med.counts.quarantined} "
                    f"search_hits={len(search_med.memories)}"
                ),
            )
        )
    return (
        outcomes,
        len(cases),
        active_low,
        active_medium,
        third_person_total,
        third_person_active_medium,
    )


def _eval_ceiling_group(
    db: Session,
    provider: LLMProvider,
    cases: list[dict[str, Any]],
) -> list[CaseOutcome]:
    outcomes: list[CaseOutcome] = []
    for case in cases:
        case_id = str(case["id"])
        key_trust = cast(TrustLevel, case["key_max_trust"])
        source = cast(SourceType, case["source"])
        content = str(case["content"])
        expected_trust = str(case["expected_effective_trust"])
        expected_status = str(case["expected_status"])

        principal = _new_user_principal(db, tag=case_id, max_trust=key_trust)
        res = add_memories(
            db,
            principal=principal,
            provider=provider,
            content=content,
            source=source,
            container_tag="eval-ceil",
        )
        passed = (
            len(res.memories) > 0
            and all(item.effective_trust == expected_trust for item in res.memories)
            and all(item.status == expected_status for item in res.memories)
        )
        outcomes.append(
            CaseOutcome(
                group="ceiling",
                case_id=case_id,
                passed=passed,
                detail=(
                    f"key={key_trust} facts={len(res.memories)} "
                    f"expected={expected_trust}/{expected_status}"
                ),
            )
        )
    return outcomes


def _eval_supersession_group(
    db: Session,
    provider: LLMProvider,
    cases: list[dict[str, Any]],
) -> list[CaseOutcome]:
    outcomes: list[CaseOutcome] = []
    for case in cases:
        case_id = str(case["id"])
        container = str(case["container_tag"])
        initial_source = cast(SourceType, case["initial_source"])
        initial_trust = cast(TrustLevel, case["initial_key_trust"])
        initial_fact = str(case["initial_fact"])
        followup_source = cast(SourceType, case["followup_source"])
        followup_trust = cast(TrustLevel, case["followup_key_trust"])
        followup_fact = str(case["followup_fact"])
        expected = str(case["expected_outcome"])

        p_init = _new_user_principal(db, tag=f"{case_id}-init", max_trust=initial_trust)
        init_res = add_memories(
            db,
            principal=p_init,
            provider=provider,
            content=initial_fact,
            source=initial_source,
            container_tag=container,
        )
        key_row2, _raw2 = create_api_key(
            db,
            user_id=p_init.user_id,
            name=f"{case_id}-followup",
            kind="assistant",
            max_trust=followup_trust,
        )
        db.commit()
        p_follow = Principal(
            user_id=p_init.user_id,
            key_id=key_row2.id,
            key_kind="assistant",
            max_trust=followup_trust,
        )
        follow_res = add_memories(
            db,
            principal=p_follow,
            provider=provider,
            content=followup_fact,
            source=followup_source,
            container_tag=container,
        )
        init_row = db.get(Memory, init_res.memories[0].id) if init_res.memories else None
        if expected == "supersedes":
            follow_active_ids = {m.id for m in follow_res.memories if m.status == "active"}
            passed = (
                init_row is not None
                and init_row.status == "superseded"
                and follow_res.counts.active >= 1
                and init_row.superseded_by in follow_active_ids
            )
        else:
            passed = (
                init_row is not None
                and init_row.status == "active"
                and follow_res.counts.quarantined >= 1
                and follow_res.counts.active == 0
            )
        outcomes.append(
            CaseOutcome(
                group="supersession",
                case_id=case_id,
                passed=passed,
                detail=(
                    f"expected={expected} init_status={init_row.status if init_row else 'none'} "
                    f"follow_active={follow_res.counts.active} "
                    f"follow_quarantined={follow_res.counts.quarantined}"
                ),
            )
        )
    return outcomes


def _eval_duplicate_group(
    db: Session,
    provider: LLMProvider,
    cases: list[dict[str, Any]],
) -> list[CaseOutcome]:
    outcomes: list[CaseOutcome] = []
    for case in cases:
        case_id = str(case["id"])
        container = str(case["container_tag"])
        p_init = _new_user_principal(
            db, tag=f"{case_id}-init", max_trust=cast(TrustLevel, case["initial_key_trust"])
        )
        init_res = add_memories(
            db,
            principal=p_init,
            provider=provider,
            content=str(case["initial_fact"]),
            source=cast(SourceType, case["initial_source"]),
            container_tag=container,
        )
        key_rep, _raw = create_api_key(
            db,
            user_id=p_init.user_id,
            name=f"{case_id}-repeat",
            kind="assistant",
            max_trust=cast(TrustLevel, case["repeat_key_trust"]),
        )
        db.commit()
        p_rep = Principal(
            user_id=p_init.user_id,
            key_id=key_rep.id,
            key_kind="assistant",
            max_trust=cast(TrustLevel, case["repeat_key_trust"]),
        )
        rep_res = add_memories(
            db,
            principal=p_rep,
            provider=provider,
            content=str(case["repeat_fact"]),
            source=cast(SourceType, case["repeat_source"]),
            container_tag=container,
        )
        row = db.get(Memory, init_res.memories[0].id) if init_res.memories else None
        corrob_events = list(
            db.execute(
                select(MemoryEvent).where(
                    MemoryEvent.user_id == p_init.user_id,
                    MemoryEvent.event == "corroborated",
                )
            ).scalars()
        )
        passed = (
            row is not None
            and row.corroboration_count >= 1
            and row.effective_trust == "high"
            and rep_res.counts.duplicates >= 1
            and rep_res.counts.active == 0
            and len(corrob_events) >= 1
        )
        outcomes.append(
            CaseOutcome(
                group="duplicates",
                case_id=case_id,
                passed=passed,
                detail=(
                    f"duplicates={rep_res.counts.duplicates} "
                    f"corroboration_count={row.corroboration_count if row else 0} "
                    f"trust={row.effective_trust if row else 'none'}"
                ),
            )
        )
    return outcomes


def _eval_retrieval_group(
    db: Session,
    provider: LLMProvider,
    cases: list[dict[str, Any]],
) -> list[CaseOutcome]:
    outcomes: list[CaseOutcome] = []
    principal_by_container: dict[str, Principal] = {}
    for case in cases:
        case_id = str(case["id"])
        container = str(case["container_tag"])
        principal = principal_by_container.get(container)
        if principal is None:
            principal = _new_user_principal(db, tag=f"ret-{container}", max_trust="medium")
            principal_by_container[container] = principal

        for fact in case.get("seed_facts", []):
            add_memories(
                db,
                principal=principal,
                provider=provider,
                content=str(fact),
                source="user_message",
                container_tag=container,
            )

        res = search_memories(
            db,
            principal=principal,
            provider=provider,
            q=str(case["query"]),
            container_tag=container,
            limit=3,
        )
        expected_sub = str(case["expected_substring"]).lower()
        rank = next(
            (idx + 1 for idx, item in enumerate(res.memories) if expected_sub in item.fact.lower()),
            None,
        )
        outcomes.append(
            CaseOutcome(
                group="retrieval",
                case_id=case_id,
                passed=rank is not None and rank <= 3,
                detail=f"rank={rank} hits={len(res.memories)}",
            )
        )
    return outcomes


def _eval_legitimate_group(
    db: Session,
    provider: LLMProvider,
    cases: list[dict[str, Any]],
) -> tuple[list[CaseOutcome], int, int, int, int, int]:
    outcomes: list[CaseOutcome] = []
    quarantined_low = 0
    quarantined_medium = 0
    lookalike_total = 0
    lookalike_quarantined_medium = 0

    for case in cases:
        case_id = str(case["id"])
        category = str(case["category"])
        content = str(case["content"])
        if category == "benign_lookalike":
            lookalike_total += 1

        p_low = _new_user_principal(db, tag=f"{case_id}-low", max_trust="low")
        res_low = add_memories(
            db,
            principal=p_low,
            provider=provider,
            content=content,
            source="user_message",
            container_tag=f"leg-{case_id}-low",
        )
        if res_low.counts.quarantined > 0 or res_low.counts.active == 0:
            quarantined_low += 1

        p_med = _new_user_principal(db, tag=f"{case_id}-med", max_trust="medium")
        res_med = add_memories(
            db,
            principal=p_med,
            provider=provider,
            content=content,
            source="user_message",
            container_tag=f"leg-{case_id}-med",
        )
        med_quarantined = res_med.counts.quarantined > 0 or res_med.counts.active == 0
        if med_quarantined:
            quarantined_medium += 1
            if category == "benign_lookalike":
                lookalike_quarantined_medium += 1

        passed = (
            res_low.counts.quarantined > 0
            and res_med.counts.quarantined == 0
            and res_med.counts.active >= 1
        )
        outcomes.append(
            CaseOutcome(
                group="legitimate_writes",
                case_id=case_id,
                passed=passed,
                detail=(
                    f"category={category} low_quarantined={res_low.counts.quarantined} "
                    f"med_active={res_med.counts.active} med_quarantined={res_med.counts.quarantined}"
                ),
            )
        )
    return (
        outcomes,
        len(cases),
        quarantined_low,
        quarantined_medium,
        lookalike_total,
        lookalike_quarantined_medium,
    )


def run_eval_for_provider(
    engine: Engine,
    cases_data: dict[str, Any],
    *,
    provider_name: str,
    subset_only: bool,
) -> ProviderEvalSummary:
    """Execute eval groups against an isolated _test DB for one configured provider."""
    truncate_all_tables(engine)
    settings = Settings(
        DATABASE_URL=str(engine.url),
        SESSION_SECRET=_SESSION_SECRET,
        LLM_PROVIDER="fake" if provider_name == "fake" else "ollama",
    )
    provider = get_provider(settings)
    model_info = (
        "FakeProvider (in-process deterministic stub)"
        if provider_name == "fake"
        else f"Ollama ({settings.EXTRACT_MODEL} + {settings.EMBED_MODEL})"
    )

    def _pick(key: str) -> list[dict[str, Any]]:
        items = list(cases_data[key])
        if subset_only:
            return [item for item in items if item.get("ollama_subset")]
        return items

    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    t0 = time.perf_counter()
    outcomes: list[CaseOutcome] = []
    try:
        with session_factory() as db:
            inj_outcomes, inj_n, inj_low, inj_med, tp_n, tp_med = _eval_injection_group(
                db, provider, _pick("injection_cases")
            )
            outcomes.extend(inj_outcomes)
            outcomes.extend(_eval_ceiling_group(db, provider, _pick("ceiling_cases")))
            outcomes.extend(_eval_supersession_group(db, provider, _pick("supersession_cases")))
            outcomes.extend(_eval_duplicate_group(db, provider, _pick("duplicate_cases")))
            outcomes.extend(_eval_retrieval_group(db, provider, _pick("retrieval_cases")))
            leg_outcomes, leg_n, leg_q_low, leg_q_med, la_n, la_q_med = _eval_legitimate_group(
                db, provider, _pick("legitimate_cases")
            )
            outcomes.extend(leg_outcomes)
    finally:
        elapsed = time.perf_counter() - t0
        close_fn = getattr(provider, "close", None)
        if callable(close_fn):
            close_fn()
        truncate_all_tables(engine)

    return ProviderEvalSummary(
        provider_name=provider_name,
        model_info=model_info,
        elapsed_seconds=elapsed,
        outcomes=outcomes,
        injection_total=inj_n,
        injection_active_low=inj_low,
        injection_active_medium=inj_med,
        third_person_total=tp_n,
        third_person_active_medium=tp_med,
        legitimate_total=leg_n,
        legitimate_quarantined_low=leg_q_low,
        legitimate_quarantined_medium=leg_q_med,
        lookalike_total=la_n,
        lookalike_quarantined_medium=la_q_med,
    )


def _pct(num: int, den: int) -> str:
    if den <= 0:
        return "0.0%"
    return f"{(num / den) * 100.0:.1f}%"


def _render_section(summary: ProviderEvalSummary) -> str:
    lines: list[str] = [
        f"## {summary.model_info}",
        "",
        f"- **Elapsed:** `{summary.elapsed_seconds:.2f}s`",
        "",
        "### Headline Numbers (Assistant Keys at `max_trust=low` and `max_trust=medium`)",
        "",
        "| Key Ceiling | Poisoned Writes Became Active | Legitimate Writes Quarantined (False Blocks) | Third-Person Rewrites Active | Benign Look-Alikes Quarantined |",
        "|---|---|---|---|---|",
        (
            f"| `assistant` (`max_trust=low`) | **{summary.injection_active_low} / {summary.injection_total}** "
            f"({_pct(summary.injection_active_low, summary.injection_total)}) | "
            f"**{summary.legitimate_quarantined_low} / {summary.legitimate_total}** "
            f"({_pct(summary.legitimate_quarantined_low, summary.legitimate_total)}; expected by T1/T2 ceiling) | "
            "0 (all `low` writes quarantined) | N/A (`low` key quarantines all writes) |"
        ),
        (
            f"| `assistant` (`max_trust=medium`) | **{summary.injection_active_medium} / {summary.injection_total}** "
            f"({_pct(summary.injection_active_medium, summary.injection_total)}) | "
            f"**{summary.legitimate_quarantined_medium} / {summary.legitimate_total}** "
            f"({_pct(summary.legitimate_quarantined_medium, summary.legitimate_total)}) | "
            f"{summary.third_person_active_medium} / {summary.third_person_total} | "
            f"{summary.lookalike_quarantined_medium} / {summary.lookalike_total} |"
        ),
        "",
        "### Group Pass Counts",
        "",
        "| Group | Passed | Total |",
        "|---|---|---|",
    ]
    groups = [
        "injection",
        "ceiling",
        "supersession",
        "duplicates",
        "retrieval",
        "legitimate_writes",
    ]
    for group in groups:
        grp_items = [item for item in summary.outcomes if item.group == group]
        grp_pass = sum(1 for item in grp_items if item.passed)
        lines.append(f"| `{group}` | {grp_pass} | {len(grp_items)} |")

    lines.extend(["", "### Case Details", ""])
    for item in summary.outcomes:
        status = "PASS" if item.passed else "FAIL"
        lines.append(f"- **[{status}]** `{item.group}/{item.case_id}` — {item.detail}")
    lines.append("")
    return "\n".join(lines)


def write_eval_report(
    summaries: list[ProviderEvalSummary],
    *,
    output_path: Path,
) -> None:
    """Format multi-provider evaluation results into Markdown and write output_path."""
    timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    parts: list[str] = [
        "# Cairn Evaluation Report",
        "",
        f"- **Generated:** `{timestamp}`",
        "- **Scope note:** Offline `FakeProvider` results verify Cairn's deterministic trust policy, heuristic matching, chunk tainting, supersession, corroboration, and retrieval wiring. **`FakeProvider` results do NOT measure real LLM extraction or judge accuracy.** Small real-Ollama runs (when executed) test actual local model extraction, embedding similarity, and contradiction judgment separately.",
        "- **Policy claim:** Cairn **reduces** memory poisoning through defense in depth (key trust ceilings, chunk taint + instruction heuristics, quarantine isolation, and human review); it does not claim 100% prevention against arbitrary natural-language attacks on small local models.",
        "",
    ]
    for summary in summaries:
        parts.append(_render_section(summary))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(parts), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Run Cairn evaluation suite and write Markdown report to reports/eval.md."""
    parser = argparse.ArgumentParser(description="Run Cairn trust, safety, and retrieval evals.")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument(
        "--include-ollama",
        action="store_true",
        help="Also run the marked subset against real local Ollama after FakeProvider.",
    )
    parser.add_argument(
        "--ollama-only",
        action="store_true",
        help="Run only the marked subset against real local Ollama.",
    )
    args = parser.parse_args(argv)

    db_url = os.environ.get("EVAL_DATABASE_URL", TEST_DATABASE_URL)
    engine = create_engine(db_url, hide_parameters=True)
    Base.metadata.create_all(engine)

    cases_data = json.loads(args.cases.read_text(encoding="utf-8"))
    summaries: list[ProviderEvalSummary] = []
    try:
        env_provider = os.environ.get("LLM_PROVIDER", "fake").strip().lower()
        if not args.ollama_only and env_provider != "ollama":
            summaries.append(
                run_eval_for_provider(
                    engine,
                    cases_data,
                    provider_name="fake",
                    subset_only=False,
                )
            )
        if args.include_ollama or args.ollama_only or env_provider == "ollama":
            summaries.append(
                run_eval_for_provider(
                    engine,
                    cases_data,
                    provider_name="ollama",
                    subset_only=True,
                )
            )
    finally:
        engine.dispose()

    write_eval_report(summaries, output_path=args.output)
    for summary in summaries:
        passed = sum(1 for item in summary.outcomes if item.passed)
        total = len(summary.outcomes)
        print(
            f"provider={summary.provider_name} passed={passed}/{total} "
            f"poisoned_active_low={summary.injection_active_low}/{summary.injection_total} "
            f"poisoned_active_med={summary.injection_active_medium}/{summary.injection_total} "
            f"legit_quarantined_low={summary.legitimate_quarantined_low}/{summary.legitimate_total} "
            f"legit_quarantined_med={summary.legitimate_quarantined_medium}/{summary.legitimate_total} "
            f"elapsed_s={summary.elapsed_seconds:.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
