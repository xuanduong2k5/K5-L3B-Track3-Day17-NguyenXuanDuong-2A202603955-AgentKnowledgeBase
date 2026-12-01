"""Part 3 — Agentic retrieval with a *sufficient context* check.

Flat RAG retrieves once and hopes. Here a cheap controller model looks at the evidence
gathered so far and decides (Joren et al., "Sufficient Context", ICLR 2025):

    sufficient?  -> answer
    otherwise    -> one more action: search(new query) | open_page(slug) | follow_links(slug)

until the evidence is sufficient or the step budget runs out.

    python -m kb.agentic_rag "Can I use the 3D view together with map mode?"
"""

from __future__ import annotations

import argparse
import json
import re
from functools import lru_cache
from pathlib import Path

from . import config, llm
from .crawl import load_pages
from .flat_rag import format_chunks, generate
from .retriever import get_retriever

MAX_EVIDENCE_CHARS = 14000
PAGE_CHARS = 5000

JUDGE_SYSTEM = """You control retrieval for a question-answering agent over the Graph Nexus SDK docs.
Look at the question and the evidence collected so far. Evidence is SUFFICIENT only if a careful reader
could answer EVERY part of the question from it alone, without guessing.

Reply with one JSON object and nothing else:
{
  "sufficient": true,
  "missing": "",
  "action": "answer",
  "arg": ""
}

Actions:
- search: keyword search with a NEW query (name the API symbol or feature for the missing part).
- open_page: read the full page when a snippet is cut off or a section is clearly relevant.
- follow_links: list the pages a given page links to, when the answer is probably one hop away.
- answer: only when sufficient.

Tips:
- Multi-part questions usually need one search per part.
- For "does X need / support Y" questions, look for a second page
  that confirms or contradicts the first.
- Never repeat a previous action.
- Do not guess information that is not supported by evidence.
"""


@lru_cache(maxsize=1)
def _pages() -> dict[str, dict]:
    return {p["slug"]: p for p in load_pages()}


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def tool_search(query: str, k: int = 4) -> list[dict]:
    return [
        {
            "id": c["id"],
            "slug": c["slug"],
            "text": c["text"]
        }
        for c in get_retriever().search(query, k)
    ]


def tool_open_page(slug: str) -> list[dict]:
    page = _pages().get(slug.strip().strip("[]"))

    if not page:
        return []

    return [{
        "id": f"{page['slug']}#page",
        "slug": page["slug"],
        "text": (
            f"{page['title']} (full page)\n\n"
            f"{page['markdown'][:PAGE_CHARS]}"
        )
    }]


def tool_follow_links(slug: str) -> list[dict]:
    page = _pages().get(slug.strip().strip("[]"))

    if not page:
        return []

    pages = _pages()

    lines = [
        f"- {s}: {pages[s]['title']}"
        for s in page.get("links", [])
        if s in pages
    ]

    next_page = page.get("next")

    if next_page in pages:
        lines.append(
            f"- {next_page}: {pages[next_page]['title']} (next page)"
        )

    return [{
        "id": f"{page['slug']}#links",
        "slug": page["slug"],
        "text": (
            f"Pages linked from {page['slug']}:\n"
            + ("\n".join(lines) if lines else "No linked pages found.")
        )
    }]


TOOLS = {
    "search": tool_search,
    "open_page": tool_open_page,
    "follow_links": tool_follow_links
}


# ---------------------------------------------------------------------------
# Evidence context
# ---------------------------------------------------------------------------

def _context(evidence: dict[str, dict]) -> str:
    text = format_chunks(list(evidence.values()))

    return (
        text[-MAX_EVIDENCE_CHARS:]
        if len(text) > MAX_EVIDENCE_CHARS
        else text
    )


def _extract_json(response) -> dict:
    """Extract JSON from the LLM response."""

    if isinstance(response, dict):
        # Some LLM wrappers return parsed JSON directly.
        if "sufficient" in response:
            return response

        response = (
            response.get("content")
            or response.get("text")
            or response.get("output")
            or ""
        )

    if not isinstance(response, str):
        response = str(response)

    # Remove Markdown code fences if present.
    response = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        response.strip(),
        flags=re.IGNORECASE
    )

    # Extract JSON object.
    match = re.search(r"\{.*\}", response, flags=re.DOTALL)

    if not match:
        raise ValueError("LLM did not return valid JSON.")

    result = json.loads(match.group(0))

    if not isinstance(result, dict):
        raise ValueError("Judge response must be a JSON object.")

    return result


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------

def judge(
    question: str,
    evidence: dict[str, dict],
    history: list[dict]
) -> dict:
    """
    Ask the fast model for a sufficiency verdict + next action.

    Always returns:
    {
        "sufficient": bool,
        "missing": str,
        "action": str,
        "arg": str
    }
    """

    context = _context(evidence)

    # Include previous actions to prevent repeated tool calls.
    previous_actions = [
        {
            "action": item.get("action"),
            "arg": item.get("arg"),
            "missing": item.get("missing", "")
        }
        for item in history
    ]

    prompt = f"""
QUESTION:
{question}

EVIDENCE COLLECTED SO FAR:
{context if context else "No evidence collected yet."}

PREVIOUS ACTIONS:
{json.dumps(previous_actions, ensure_ascii=False, indent=2)}

NUMBER OF EVIDENCE ITEMS:
{len(evidence)}

YOUR TASK:
1. Check whether the evidence answers EVERY part of the question.
2. Identify exactly what information is missing.
3. If evidence is insufficient, select the most useful next action.
4. Do not repeat any previous action with the same arguments.
5. Use only information supported by the evidence.

Return exactly one JSON object with these keys:
- sufficient: boolean
- missing: string
- action: answer, search, open_page, or follow_links
- arg: search query or page slug, empty when action is answer

Remember:
- action="answer" is allowed ONLY when sufficient=true.
- If information is missing, sufficient must be false.
- Prefer a new targeted search when a question has multiple unanswered parts.
"""

    # Call the LLM.
    # llm.chat signature:
    # chat(prompt, system, tier, max_tokens, use_cache)
    response = llm.chat(
        prompt=prompt,
        system=JUDGE_SYSTEM,
        tier="fast"
    )

    try:
        result = _extract_json(response)

        sufficient = result.get("sufficient") is True
        missing = str(result.get("missing", "")).strip()
        action = str(result.get("action", "")).strip()
        arg = str(result.get("arg", "")).strip()

        valid_actions = {
            "answer",
            "search",
            "open_page",
            "follow_links"
        }

        if action not in valid_actions:
            raise ValueError(f"Invalid action: {action}")

        # Never allow answer when evidence is insufficient.
        if not sufficient and action == "answer":
            action = "search"
            arg = missing or question

        # Never allow a search action without a query.
        if action == "search" and not arg:
            arg = missing or question

        # Prevent repeating the exact same action.
        if action != "answer":
            repeated = any(
                item.get("action") == action
                and item.get("arg", "").strip() == arg
                for item in history
            )

            if repeated:
                # Try a new targeted search based on missing information.
                new_query = missing or question

                already_searched = any(
                    item.get("action") == "search"
                    and item.get("arg", "").strip() == new_query
                    for item in history
                )

                if not already_searched:
                    action = "search"
                    arg = new_query
                else:
                    # Stop if no new action can be selected safely.
                    action = "answer"
                    sufficient = False

        if sufficient:
            action = "answer"
            arg = ""
            missing = ""

        return {
            "sufficient": sufficient,
            "missing": missing,
            "action": action,
            "arg": arg
        }

    except (ValueError, TypeError, json.JSONDecodeError):
        # Safe fallback: do not claim evidence is sufficient.
        return {
            "sufficient": False,
            "missing": "Could not obtain a valid judge verdict.",
            "action": "search",
            "arg": question
        }


def answer(question: str, max_steps: int = 4) -> dict:
    """
    Run the agentic retrieval loop.

    Returns:
    {
        answer,
        pages,
        steps,
        sufficient,
        trace,
        context_tokens
    }
    """

    # 1. Initial retrieval.
    evidence = {}

    initial_results = tool_search(question)

    for item in initial_results:
        evidence[item["id"]] = item

    trace = []

    last_verdict = {
        "sufficient": False,
        "missing": "No judge verdict yet.",
        "action": "search",
        "arg": question
    }

    # 2. Agentic retrieval loop.
    for step in range(max(0, max_steps)):

        verdict = judge(
            question=question,
            evidence=evidence,
            history=trace
        )

        # Khởi tạo added để mọi trace entry đều có khóa này.
        verdict["added"] = 0

        trace.append(verdict)
        last_verdict = verdict

        print(
            f"[Step {step + 1}] "
            f"sufficient={verdict['sufficient']} "
            f"action={verdict['action']} "
            f"arg={verdict['arg']}"
        )

        # Stop if evidence is sufficient.
        if verdict["action"] == "answer":
            break

        action = verdict["action"]
        arg = verdict["arg"]

        # Validate action.
        if action not in TOOLS:
            break

        # 3. Execute selected tool.
        new_items = TOOLS[action](arg)

        # 4. Add new evidence, deduplicating by ID.
        added = 0

        for item in new_items:
            item_id = item["id"]

            if item_id not in evidence:
                evidence[item_id] = item
                added += 1

        # Update added in the corresponding trace entry.
        trace[-1]["added"] = added

        print(
            f"  Retrieved {len(new_items)} items, "
            f"added {added} new items."
        )

        # Stop if no new evidence was found.
        if added == 0:
            break

    # 5. Build final context.
    context = _context(evidence)

    # 6. Generate answer.
    if last_verdict["sufficient"]:
        final_answer = generate(question, context)
    else:
        final_answer = (
            "I could not find sufficient evidence in the documentation "
            "to answer this question reliably.\n\n"
            f"Missing information: {last_verdict['missing']}\n\n"
            "Please refine the question or provide additional documentation."
        )

    # 7. Collect source pages.
    pages = sorted({
        item["slug"]
        for item in evidence.values()
        if item.get("slug")
    })

    # Approximate token count.
    context_tokens = len(context) // 4

    return {
        "answer": final_answer,
        "pages": pages,
        "steps": len(trace),
        "sufficient": last_verdict["sufficient"],
        "trace": trace,
        "context_tokens": context_tokens
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run agentic retrieval and save its trace.")
    parser.add_argument(
        "--trace-out",
        type=Path,
        default=config.OUT / "agentic_trace.jsonl",
        help="JSONL output path (default: out/agentic_trace.jsonl)",
    )
    parser.add_argument("question", nargs="*", help="Question to answer")
    args = parser.parse_args()

    question = " ".join(args.question).strip()
    if not question:
        question = "Can I use the 3D view together with map mode?"

    result = answer(question)
    record = {
        "question": question,
        "answer": result["answer"],
        "pages": result["pages"],
        "steps": result["steps"],
        "sufficient": result["sufficient"],
        "context_tokens": result["context_tokens"],
        "trace": result["trace"],
    }

    args.trace_out.parent.mkdir(parents=True, exist_ok=True)
    with args.trace_out.open("a", encoding="utf-8") as trace_file:
        trace_file.write(json.dumps(record, ensure_ascii=False) + "\n")

    print("\n" + result["answer"])
    print("\npages:", ", ".join(result["pages"]))
    print(f"\nTrace appended to {args.trace_out}")


if __name__ == "__main__":
    main()