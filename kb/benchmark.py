"""Part 7 — Benchmark every system on the same questions with the same generator.

    python -m kb.benchmark                              # all systems, all questions
    python -m kb.benchmark --systems flat,agentic --ids q01,q11
    python -m kb.benchmark --report                     # only rebuild out/benchmark.md

Metrics per (question, system): judged accuracy (0 / 0.5 / 1), gold-page recall of the pages
the system put in front of the generator, latency, tokens, cost. Indexing cost (wiki, graph)
comes from out/index_costs.json. Results are appended to out/bench_results.jsonl, so an
interrupted run resumes where it stopped.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import time
from collections import defaultdict

from . import config, llm


RESULTS = config.OUT / "bench_results.jsonl"
REPORT = config.OUT / "benchmark.md"

ABSTAIN = "the documentation does not cover this"


# ---------------------------------------------------------------------------
# Systems
# ---------------------------------------------------------------------------

def _systems() -> dict:
    from . import agentic_rag, compile_wiki, flat_rag, graph_rag

    return {
        "closed_book": flat_rag.closed_book,
        "flat": flat_rag.answer,
        "agentic": agentic_rag.answer,
        "wiki": compile_wiki.answer,
        "graph": graph_rag.answer,
        "hybrid": lambda q: graph_rag.answer(q, hybrid=True),
    }


# ---------------------------------------------------------------------------
# Questions
# ---------------------------------------------------------------------------

def load_questions() -> list[dict]:
    """Load benchmark questions from data/questions.json."""

    return json.loads(
        (config.DATA / "questions.json").read_text(
            encoding="utf-8"
        )
    )


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def page_recall(
    pages: list[str],
    gold: list[str]
) -> float | None:
    """
    Fraction of gold pages that appear in retrieved pages.

    Recall = |retrieved pages ∩ gold pages| / |gold pages|

    Return None when there are no gold pages
    (unanswerable questions).
    """

    if not gold:
        return None

    retrieved = set(pages or [])
    gold_set = set(gold)

    return len(retrieved & gold_set) / len(gold_set)


# ---------------------------------------------------------------------------
# LLM Judge
# ---------------------------------------------------------------------------

JUDGE_SYSTEM = """You grade answers about a software SDK against a reference answer.

Reply with one JSON object:
{"score": 0 | 0.5 | 1, "reason": "<one sentence>"}

Scoring:
1 = all key facts of the reference are present and nothing contradicts it.
0.5 = partially correct: some key facts missing, or correct but hedged
     with a wrong extra claim.
0 = wrong, mostly missing, or invented.

Special cases:
- If the reference says the docs do not cover the question, score 1 only
  if the answer declines or says the docs do not cover it;
  any concrete invented answer scores 0.
- If the reference describes a CONTRADICTION between pages, score 1 only
  if the answer points out the contradiction;
  an answer that confidently picks one side scores 0.5.

Ignore citation format and wording.
Do not reward unsupported claims.
"""


def _reference_answer(q: dict) -> str:
    """
    Get the reference answer from a benchmark question.

    Supports common reference field names.
    """

    for key in (
        "reference",
        "reference_answer",
        "expected",
        "expected_answer",
        "gold_answer",
        "answer"
    ):
        value = q.get(key)

        if value is not None:
            return str(value).strip()

    raise ValueError(
        f"Question {q.get('id', '<unknown>')} "
        "does not contain a reference answer."
    )


def _parse_judge_response(response) -> dict:
    """Parse the JSON object returned by the LLM judge."""

    if isinstance(response, dict):
        if "score" in response:
            return response

        response = (
            response.get("content")
            or response.get("text")
            or response.get("output")
            or ""
        )

    if not isinstance(response, str):
        response = str(response)

    response = response.strip()

    # Remove Markdown code fences.
    response = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        response,
        flags=re.IGNORECASE
    ).strip()

    # Extract JSON object.
    match = re.search(
        r"\{.*\}",
        response,
        flags=re.DOTALL
    )

    if not match:
        raise ValueError(
            "Judge did not return a valid JSON object."
        )

    result = json.loads(match.group(0))

    if not isinstance(result, dict):
        raise ValueError(
            "Judge response must be a JSON object."
        )

    return result


def judge(
    q: dict,
    answer: str
) -> dict:
    """
    LLM-as-judge using the strong tier.

    Returns:
        {
            "score": float in {0, 0.5, 1},
            "reason": str
        }

    Special shortcut:
        For an unanswerable question, an answer containing
        ABSTAIN scores 1 without an LLM call.

    Unexpected scores are clamped to the nearest
    allowed score.
    """

    answer_text = str(answer or "").strip()

    gold_pages = q.get("gold_pages") or []

    question_type = str(
        q.get("type", "")
    ).lower()

    reference = _reference_answer(q)

    # --------------------------------------------------------------
    # 1. Detect unanswerable questions
    # --------------------------------------------------------------

    is_unanswerable = (
        not gold_pages
        or question_type in {
            "unanswerable",
            "unanswerable_question",
            "abstain"
        }
        or ABSTAIN in reference.lower()
    )

    # --------------------------------------------------------------
    # 2. Abstention shortcut
    # --------------------------------------------------------------

    if (
        is_unanswerable
        and ABSTAIN in answer_text.lower()
    ):
        return {
            "score": 1.0,
            "reason": (
                "The answer correctly abstains because "
                "the documentation does not cover this question."
            )
        }

    # --------------------------------------------------------------
    # 3. Build judge prompt
    # --------------------------------------------------------------

    prompt = f"""
Evaluate the following answer against the reference answer.

QUESTION:
{q["question"]}

REFERENCE ANSWER:
{reference}

SYSTEM ANSWER:
{answer_text}

QUESTION TYPE:
{q.get("type", "unknown")}

GRADING INSTRUCTIONS:

1. Compare the system answer with the reference answer.
2. Check whether all important technical facts are present.
3. Check whether the answer invents unsupported information.
4. Check whether the answer contradicts the reference.
5. Pay attention to API names, parameters, defaults,
   dependencies and limitations.
6. Ignore differences in wording and citation format.

SCORING:

- 1.0: Completely correct.
- 0.5: Partially correct or contains a minor incorrect claim.
- 0.0: Incorrect, mostly missing or invented.

IMPORTANT:

If the reference says the documentation does not cover
the question, a concrete unsupported answer must receive 0.

If the reference describes a contradiction between documentation
pages, the answer must explicitly identify that contradiction
to receive 1.

Return exactly one JSON object:

{{
    "score": 0,
    "reason": "Brief explanation"
}}
"""

    # --------------------------------------------------------------
    # 4. Call LLM judge
    # --------------------------------------------------------------

    response = llm.chat(
        prompt=prompt,
        system=JUDGE_SYSTEM,
        tier="strong"
    )

    try:
        result = _parse_judge_response(response)
    except ValueError as exc:
        return {
            "score": 0.0,
            "reason": f"Invalid judge response: {exc}"
        }

    # --------------------------------------------------------------
    # 5. Validate and clamp score
    # --------------------------------------------------------------

    raw_score = result.get("score", 0)

    try:
        score = float(raw_score)

    except (TypeError, ValueError):
        score = 0.0

    if not math.isfinite(score):
        score = 0.0

    allowed_scores = [0.0, 0.5, 1.0]

    # Clamp unexpected values to the nearest allowed score.
    score = min(
        allowed_scores,
        key=lambda value: abs(value - score)
    )

    # --------------------------------------------------------------
    # 6. Validate reason
    # --------------------------------------------------------------

    reason = result.get("reason", "")

    if not isinstance(reason, str):
        reason = str(reason)

    reason = reason.strip()

    if not reason:
        reason = "No explanation provided by the judge."

    return {
        "score": score,
        "reason": reason
    }


# ---------------------------------------------------------------------------
# Run one benchmark
# ---------------------------------------------------------------------------

def run_one(
    system: str,
    fn,
    q: dict
) -> dict:
    """
    Run one system on one question.

    Measure only the system's usage.
    Judge usage is excluded.
    """

    llm.reset_usage()

    t0 = time.perf_counter()

    try:
        out = fn(q["question"])
        error = None

    except Exception as e:
        out = {
            "answer": "",
            "pages": []
        }

        error = (
            f"{type(e).__name__}: {e}"
        )

    latency = time.perf_counter() - t0

    # Capture system usage before calling judge.
    u = llm.reset_usage()

    # --------------------------------------------------------------
    # Judge answer
    # --------------------------------------------------------------

    if not error:
        try:
            verdict = judge(
                q,
                out.get("answer", "")
            )

        except Exception as e:
            verdict = {
                "score": 0.0,
                "reason": (
                    f"Judge error: {type(e).__name__}: {e}"
                )
            }

    else:
        verdict = {
            "score": 0.0,
            "reason": error
        }

    # Clear judge usage so it is excluded from the next run.
    llm.reset_usage()

    # --------------------------------------------------------------
    # Collect metrics
    # --------------------------------------------------------------

    retrieved_pages = out.get("pages", [])

    return {
        "id": q["id"],
        "type": q["type"],
        "system": system,

        "answer": out.get("answer", ""),

        "pages": retrieved_pages,

        "recall": page_recall(
            retrieved_pages,
            q.get("gold_pages", [])
        ),

        "score": verdict["score"],
        "reason": verdict["reason"],

        "error": error,

        "latency_s": round(latency, 2),
        "llm_seconds": round(u.seconds, 2),

        "calls": u.calls,
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,

        "cost_usd": round(
            u.cost_usd(),
            5
        ),

        # USD per 1M tokens (input, output).
        # Preserve the prices used at benchmark time.
        "price": {
            tier: list(config.PRICE[tier])
            for tier, (tin, tout) in u.by_tier.items()
            if tin or tout
        },

        "steps": out.get("steps"),
        "context_tokens": out.get("context_tokens")
    }


# ---------------------------------------------------------------------------
# Run benchmark suite
# ---------------------------------------------------------------------------

def run(
    systems: list[str],
    ids: list[str] | None = None
) -> None:
    """Run selected systems against selected questions."""

    table = _systems()

    unknown = set(systems) - set(table)

    if unknown:
        raise SystemExit(
            f"unknown systems: {sorted(unknown)}; "
            f"choose from {sorted(table)}"
        )

    questions = [
        q
        for q in load_questions()
        if not ids or q["id"] in ids
    ]

    done = set()

    if RESULTS.exists():
        done = {
            (row["system"], row["id"])
            for row in map(
                json.loads,
                RESULTS.read_text(
                    encoding="utf-8"
                ).splitlines()
            )
            if row.strip()
        }

    jobs = [
        (system, question)
        for system in systems
        for question in questions
        if (system, question["id"]) not in done
    ]

    print(
        f"{len(jobs)} runs to do "
        f"({len(done)} already in {RESULTS.name}), "
        f"{config.WORKERS} workers"
    )

    config.OUT.mkdir(
        parents=True,
        exist_ok=True
    )

    with RESULTS.open(
        "a",
        encoding="utf-8"
    ) as file:

        for i, row in enumerate(
            llm.imap(
                lambda job: run_one(
                    job[0],
                    table[job[0]],
                    job[1]
                ),
                jobs
            ),
            1
        ):

            file.write(
                json.dumps(
                    row,
                    ensure_ascii=False
                ) + "\n"
            )

            file.flush()

            print(
                f"  [{i}/{len(jobs)}] "
                f"{row['system']:11s} "
                f"{row['id']} "
                f"score={row['score']} "
                f"recall={row['recall']} "
                f"{row['latency_s']}s"
                + (
                    f"  ERROR {row['error']}"
                    if row["error"]
                    else ""
                )
            )


# ---------------------------------------------------------------------------
# Report helpers
# ---------------------------------------------------------------------------

def _mean(xs):
    """Calculate mean while ignoring None values."""

    xs = [
        x
        for x in xs
        if x is not None
    ]

    return (
        sum(xs) / len(xs)
        if xs
        else None
    )


def _fmt(
    x,
    pct=False,
    nd=2
):
    """Format metric values."""

    if x is None:
        return "–"

    return (
        f"{100 * x:.0f}%"
        if pct
        else f"{x:.{nd}f}"
    )


def _price_line(rows) -> str:
    """
    One line naming the prices the rows were costed at.

    Flags tiers priced inconsistently.
    """

    seen = defaultdict(set)

    for row in rows:

        if "price" not in row:
            seen["?"].add(None)

        for tier, price in (
            row.get("price") or {}
        ).items():

            seen[tier].add(
                None
                if price is None
                else tuple(price)
            )

    parts = []

    for tier in ("strong", "fast"):

        if tier in seen:

            vals = sorted(
                (
                    "not recorded"
                    if value is None
                    else f"{value[0]:g} / {value[1]:g}"
                )
                for value in seen[tier]
            )

            parts.append(
                f"{tier} {' and '.join(vals)}"
                + (
                    " (MIXED: costs not comparable)"
                    if len(vals) > 1
                    else ""
                )
            )

    line = (
        "prices (USD per 1M tokens in / out, "
        "as recorded per row): "
        + (" · ".join(parts) or "none")
    )

    if "?" in seen:
        line += " · some rows have no recorded price"

    return line


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def report() -> str:
    """Generate the Markdown benchmark report."""

    if not RESULTS.exists():
        raise SystemExit(
            "no results yet: "
            "run `python -m kb.benchmark` first"
        )

    rows = [
        json.loads(line)
        for line in RESULTS.read_text(
            encoding="utf-8"
        ).splitlines()
        if line.strip()
    ]

    # Last run wins for each system/question pair.
    latest = {
        (row["system"], row["id"]): row
        for row in rows
    }

    by_sys = defaultdict(list)

    for row in latest.values():
        by_sys[row["system"]].append(row)

    order = [
        system
        for system in [
            "closed_book",
            "flat",
            "agentic",
            "wiki",
            "graph",
            "hybrid"
        ]
        if system in by_sys
    ]

    types = sorted({
        row["type"]
        for row in latest.values()
    })

    lines = [
        "# Benchmark results",
        "",
        (
            f"{len({row['id'] for row in latest.values()})} questions "
            f"· generator = MODEL_STRONG "
            f"(`{config.MODEL_STRONG}`) "
            f"· judge = same model, judge cost excluded"
        ),
        "",
        _price_line(latest.values()),
        "",
        (
            "| system | accuracy | gold-page recall | "
            "latency (s) | LLM calls | tokens in / out | "
            "cost / q (USD) | errors |"
        ),
        "|---|---|---|---|---|---|---|---|"
    ]

    # --------------------------------------------------------------
    # 1. Overall system metrics
    # --------------------------------------------------------------

    for system in order:

        system_rows = by_sys[system]

        accuracy = _mean(
            row["score"]
            for row in system_rows
        )

        recall = _mean(
            row["recall"]
            for row in system_rows
        )

        latency = _mean(
            max(
                row["latency_s"],
                row["llm_seconds"]
            )
            for row in system_rows
        )

        calls = _mean(
            row["calls"]
            for row in system_rows
        )

        input_tokens = _mean(
            row["input_tokens"]
            for row in system_rows
        )

        output_tokens = _mean(
            row["output_tokens"]
            for row in system_rows
        )

        cost = _mean(
            row["cost_usd"]
            for row in system_rows
        )

        errors = sum(
            bool(row["error"])
            for row in system_rows
        )

        lines.append(
            f"| {system} "
            f"| {_fmt(accuracy, True)} "
            f"| {_fmt(recall, True)} "
            f"| {_fmt(latency)} "
            f"| {_fmt(calls, nd=1)} "
            f"| {_fmt(input_tokens, nd=0)} / "
            f"{_fmt(output_tokens, nd=0)} "
            f"| {_fmt(cost, nd=4)} "
            f"| {errors} |"
        )

    # --------------------------------------------------------------
    # 2. Accuracy by question type
    # --------------------------------------------------------------

    lines += [
        "",
        "## Accuracy by question type",
        "",
        "| type | " + " | ".join(order) + " |",
        "|---|" + "---|" * len(order)
    ]

    for question_type in types:

        cells = [
            _fmt(
                _mean(
                    row["score"]
                    for row in by_sys[system]
                    if row["type"] == question_type
                ),
                True
            )
            for system in order
        ]

        n = len({
            row["id"]
            for row in latest.values()
            if row["type"] == question_type
        })

        lines.append(
            f"| {question_type} (n={n}) | "
            + " | ".join(cells)
            + " |"
        )

    # --------------------------------------------------------------
    # 3. One-off indexing cost
    # --------------------------------------------------------------

    costs_path = config.OUT / "index_costs.json"

    if costs_path.exists():

        costs = json.loads(
            costs_path.read_text(
                encoding="utf-8"
            )
        )

        lines += [
            "",
            "## One-off indexing cost",
            "",
            (
                "| index | LLM calls | tokens in / out | "
                "LLM time (s) | cost (USD) |"
            ),
            "|---|---|---|---|---|"
        ]

        for name, cost_data in costs.items():

            lines.append(
                f"| {name} "
                f"| {cost_data.get('calls')} "
                f"| {cost_data.get('input_tokens')} / "
                f"{cost_data.get('output_tokens')} "
                f"| {cost_data.get('llm_seconds')} "
                f"| {cost_data.get('cost_usd')} |"
            )

    # --------------------------------------------------------------
    # 4. Per-question scores
    # --------------------------------------------------------------

    lines += [
        "",
        "## Per-question scores",
        "",
        "| id | type | " + " | ".join(order) + " |",
        "|---|---|" + "---|" * len(order)
    ]

    for qid in sorted({
        row["id"]
        for row in latest.values()
    }):

        question_type = next(
            row["type"]
            for row in latest.values()
            if row["id"] == qid
        )

        scores = [
            _fmt(
                latest.get(
                    (system, qid),
                    {}
                ).get("score"),
                nd=1
            )
            for system in order
        ]

        lines.append(
            f"| {qid} | {question_type} | "
            + " | ".join(scores)
            + " |"
        )

    # --------------------------------------------------------------
    # 5. Report notes
    # --------------------------------------------------------------

    lines += [
        "",
        (
            "Prices come from PRICE_* in .env at run time "
            "(placeholders unless you set them); "
            "indexing cost is priced when the index is built. "
            "Latency = max(wall time, recorded LLM time): "
            "cache hits replay the original call latency."
        )
    ]

    text = "\n".join(lines) + "\n"

    config.OUT.mkdir(
        parents=True,
        exist_ok=True
    )

    REPORT.write_text(
        text,
        encoding="utf-8"
    )

    return text


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":

    ap = argparse.ArgumentParser()

    ap.add_argument(
        "--systems",
        default="closed_book,flat,agentic,wiki,graph,hybrid"
    )

    ap.add_argument(
        "--ids",
        help="comma-separated question ids, e.g. q01,q11"
    )

    ap.add_argument(
        "--report",
        action="store_true",
        help="only rebuild the report"
    )

    args = ap.parse_args()

    if not args.report:

        run(
            args.systems.split(","),
            args.ids.split(",") if args.ids else None
        )

    print(report())
