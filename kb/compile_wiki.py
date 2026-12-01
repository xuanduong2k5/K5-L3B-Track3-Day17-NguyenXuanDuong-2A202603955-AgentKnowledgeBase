"""Part 4 — Enrichment + compiled wiki ("LLM wiki", Karpathy 2026).

RAG re-discovers knowledge at every question. A compiled wiki does the reading ONCE:

  1. enrich   - per page: summary, topic tags (closed vocabulary), atomic facts      (fast model)
  2. dedup    - detect near-duplicate pages (Timeline JS vs Timeline React) by shingles (no LLM)
  3. compile  - per topic: one article from the member pages' facts PLUS related facts from
                other pages, with a "Conflicts" section when sources disagree        (strong model)
  4. lint     - collect every conflict into data/wiki/_lint.md; write data/wiki/index.md

    python -m kb.compile_wiki              # build data/wiki/ (~110 fast + ~25 strong calls)
    python -m kb.compile_wiki --ask "Does PDF export need a third-party library?"
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from functools import lru_cache

from . import config, llm
from .chunking import heading_chunks
from .crawl import load_pages
from .flat_rag import generate
from .retriever import BM25, Retriever, tokenize


# -------------------------------------------------------------------
# Topic vocabulary
# -------------------------------------------------------------------

# Closed topic vocabulary: a fixed list keeps tagging consistent across 110 pages.
TOPICS = {
    "getting-started": "installing and importing Nexus, chart basics, architecture, first chart",
    "frameworks": "using Nexus with React, Angular, Vue, plain JavaScript; component references",
    "build-typescript": "Webpack, Rollup, TypeScript declarations, UMD and ESM bundles",
    "versions-upgrading": "upgrading, release cadence, deprecation process, alpha and beta features",
    "dependencies-security": "third-party libraries, runtime dependencies, security, obfuscation",
    "data-loading": "loading and merging data, serialize, data format, Neo4j",
    "layouts": "chart.layout, organic/sequential/radial layouts, arrangements",
    "combos": "combos, opening and closing combos, arrangements inside combos",
    "styling-fonts": "node, link and combo styling, fonts, font icons, right-to-left text",
    "events-interaction": "events, handlers, user interaction",
    "rendering-performance": "WebGL and canvas rendering, performance, resizing",
    "map-mode": "map mode, Leaflet, geographic positions",
    "3d-view": "3D view, camera, perspective",
    "export": "chart.export, PDF, PNG, JPEG and SVG export, image formats, CORS",
    "graph-analysis": "graph engine, centrality measures, neighbours, self links",
    "aggregate-links": "link aggregation, aggregate links API",
    "time": "time bar, time zones, handling time",
    "timeline-component": "Nexus Timeline essentials, entities, markers, heatmap, scales, time series, data, events",
    "timeline-migration": "migrating to Timeline 2.0, removed and replaced APIs",
    "accessibility": "accessibility, keyboard, screen readers",
    "troubleshooting": "troubleshooting, coding and testing tips, asynchronous JavaScript",
    "examples": "example applications and demos",
}


# -------------------------------------------------------------------
# LLM system prompts
# -------------------------------------------------------------------

NOTES_SYSTEM = """You index one documentation page of the Graph Nexus JavaScript SDK.
Reply with one JSON object and nothing else:
{"summary": "<one sentence, at most 30 words>",
 "topics": ["<1 to 3 topic ids from the list>"],
 "facts": ["<atomic fact>", ...]}
Facts: at most 10, each one self-contained sentence that names its subject (write "PDF export needs no
dependency", not "It needs none"). Keep exact API names, option names, defaults, version numbers,
limitations and requirements. Copy claims faithfully even if they look wrong."""

COMPILE_SYSTEM = """You maintain a compiled wiki about the Graph Nexus JavaScript SDK.
Write one markdown article for the given topic, using ONLY the facts provided. Every bullet ends with
its source slug(s) in square brackets, e.g. [graph-nexus-features-pdf-export].
Structure:
# <Topic title>
<2-3 sentence overview>
## Key facts
- ...
## How to
- <short procedural notes, if the facts support any>
## Conflicts and caveats
- Compare facts from DIFFERENT pages. If two sources disagree (e.g. one says "no dependency", another
  says a library is required), write "CONFLICT: <claim A> [slug-a] vs <claim B> [slug-b]".
- Write "None found." if nothing disagrees.
## Related topics
- <topic ids>"""


NOTES_FILE = config.OUT / "page_notes.json"


# -------------------------------------------------------------------
# JSON parsing helper
# -------------------------------------------------------------------

def _parse_json_response(response) -> dict:
    """Parse a JSON object returned by the LLM."""

    if isinstance(response, dict):
        if any(
            key in response
            for key in ("summary", "topics", "facts")
        ):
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
        raise ValueError("LLM did not return valid JSON.")

    result = json.loads(match.group(0))

    if not isinstance(result, dict):
        raise ValueError("LLM response must be a JSON object.")

    return result


# -------------------------------------------------------------------
# 1. Enrich: page notes
# -------------------------------------------------------------------

def page_notes(page: dict) -> dict:
    """
    Generate summary, topics and facts for one documentation page.

    - Use fast model.
    - Send title, slug, section and markdown.
    - Filter topics against TOPICS.
    - Return summary, topics and facts.
    """

    title = page.get("title", "")
    slug = page.get("slug", "")
    section = page.get("section", "")
    markdown = page.get("markdown", "")[:6000]

    # Prepare the allowed topic vocabulary.
    topic_list = {
        topic_id: description
        for topic_id, description in TOPICS.items()
    }

    prompt = f"""
Analyze the following Graph Nexus SDK documentation page.

PAGE INFORMATION:
Title: {title}
Slug: {slug}
Section: {section}

PAGE CONTENT:
{markdown}

ALLOWED TOPICS:
{json.dumps(topic_list, ensure_ascii=False, indent=2)}

YOUR TASK:

1. Write a concise summary of the page in one sentence.
   Maximum 30 words.

2. Select 1 to 3 relevant topics.
   You MUST select topic IDs from ALLOWED TOPICS.
   Never invent new topic IDs.

3. Extract up to 10 atomic facts from the page.
   Each fact must:
   - Be a self-contained sentence.
   - Explicitly name its subject.
   - Preserve exact API names and option names.
   - Preserve defaults, version numbers and limitations.
   - Only contain information supported by the page.

4. Do not infer missing information.

Return exactly one JSON object:

{{
    "summary": "One sentence summary",
    "topics": ["topic-id-1"],
    "facts": [
        "Fact 1",
        "Fact 2"
    ]
}}
"""

    try:
        response = llm.chat(
            prompt=prompt,
            system=NOTES_SYSTEM,
            tier="fast"
        )

        result = _parse_json_response(response)

        # Validate summary.
        summary = result.get("summary", "")

        if not isinstance(summary, str):
            summary = ""

        summary = summary.strip()

        if not summary:
            summary = f"Documentation page about {title or slug}."

        # Validate and filter topics.
        raw_topics = result.get("topics", [])

        if not isinstance(raw_topics, list):
            raw_topics = []

        valid_topics = []

        for topic in raw_topics:
            if (
                isinstance(topic, str)
                and topic in TOPICS
                and topic not in valid_topics
            ):
                valid_topics.append(topic)

        # Keep at most 3 valid topics.
        valid_topics = valid_topics[:3]

        # Default topic if no valid topic is returned.
        if not valid_topics:
            is_example = any(
                "example" in str(value).lower()
                for value in (slug, title, section)
            )

            valid_topics = (
                ["examples"]
                if is_example
                else ["getting-started"]
            )

        # Validate facts.
        raw_facts = result.get("facts", [])

        if not isinstance(raw_facts, list):
            raw_facts = []

        facts = []

        for fact in raw_facts:
            if isinstance(fact, str):
                fact = fact.strip()

                if fact and fact not in facts:
                    facts.append(fact)

            if len(facts) >= 10:
                break

        return {
            "summary": summary,
            "topics": valid_topics,
            "facts": facts
        }

    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        print(
            f"  [page_notes] Failed for {slug}: {exc}"
        )

        is_example = any(
            "example" in str(value).lower()
            for value in (slug, title, section)
        )

        return {
            "summary": f"Documentation page about {title or slug}.",
            "topics": (
                ["examples"]
                if is_example
                else ["getting-started"]
            ),
            "facts": []
        }


def enrich(pages: list[dict]) -> dict[str, dict]:
    """Generate or reuse page notes."""

    cached = (
        json.loads(NOTES_FILE.read_text(encoding="utf-8"))
        if NOTES_FILE.exists()
        else {}
    )

    todo = [
        page
        for page in pages
        if page["slug"] not in cached
    ]

    if todo:
        print(
            f"  enriching {len(todo)} pages "
            f"with {config.WORKERS} workers ..."
        )

        for page, notes in zip(
            todo,
            llm.pmap(page_notes, todo)
        ):
            cached[page["slug"]] = notes

        NOTES_FILE.write_text(
            json.dumps(
                cached,
                indent=1,
                ensure_ascii=False
            ),
            encoding="utf-8"
        )

    return {
        page["slug"]: cached[page["slug"]]
        for page in pages
    }


# -------------------------------------------------------------------
# 2. Deduplication
# -------------------------------------------------------------------

def shingles(text: str, n: int = 5) -> set[str]:
    """Create a set of n-word shingles."""

    words = re.findall(
        r"[a-z0-9]+",
        text.lower()
    )

    return {
        " ".join(words[i:i + n])
        for i in range(max(0, len(words) - n + 1))
    }


def find_near_duplicates(
    pages: list[dict],
    threshold: float = 0.5
) -> dict[str, str]:
    """
    Map each duplicate slug -> its canonical slug.

    Two pages are near-duplicates when the Jaccard similarity
    of their 5-word shingles is >= threshold.

    Rules:
    - Canonical page is the slug that sorts first.
    - Compare only pages from different sections.
    - Never map a canonical page to another page.
    """

    # Sort pages by slug to establish canonical order.
    sorted_pages = sorted(
        pages,
        key=lambda page: page["slug"]
    )

    # Precompute shingles for every page.
    page_shingles = {
        page["slug"]: shingles(
            page.get("markdown", ""),
            n=5
        )
        for page in sorted_pages
    }

    duplicates = {}

    # Only canonical pages are stored here.
    canonical_pages = []

    for page in sorted_pages:
        slug = page["slug"]
        section = page.get("section", "")

        current_shingles = page_shingles[slug]

        # Empty content cannot be reliably compared.
        if not current_shingles:
            canonical_pages.append(page)
            continue

        matched_canonical = None

        # Compare against earlier canonical pages only.
        for candidate in canonical_pages:
            candidate_slug = candidate["slug"]
            candidate_section = candidate.get("section", "")

            # Only compare pages from different sections.
            if section == candidate_section:
                continue

            candidate_shingles = page_shingles[candidate_slug]

            if not candidate_shingles:
                continue

            # Calculate Jaccard similarity.
            intersection = len(
                current_shingles & candidate_shingles
            )

            union = len(
                current_shingles | candidate_shingles
            )

            similarity = (
                intersection / union
                if union
                else 0.0
            )

            if similarity >= threshold:
                matched_canonical = candidate_slug

                print(
                    f"  [duplicate] {slug} -> {candidate_slug} "
                    f"(Jaccard={similarity:.3f})"
                )

                break

        if matched_canonical:
            duplicates[slug] = matched_canonical
        else:
            # This page becomes a canonical page.
            canonical_pages.append(page)

    return duplicates


# -------------------------------------------------------------------
# 3. Compile topic articles
# -------------------------------------------------------------------

def compile_topic(
    topic: str,
    member_facts: list[tuple[str, str]],
    related_facts: list[tuple[str, str]],
    duplicates: list[tuple[str, str]]
) -> str:
    """
    Return the Markdown article for one topic.

    member_facts / related_facts:
        [(slug, fact)]

    Related facts come from pages NOT tagged with this topic.
    They help identify cross-page conflicts.

    duplicates:
        [(duplicate_slug, canonical_slug)]

    Uses the strong model and COMPILE_SYSTEM.
    """

    if topic not in TOPICS:
        raise ValueError(f"Unknown topic: {topic}")

    topic_description = TOPICS[topic]

    def format_facts_by_source(
        facts: list[tuple[str, str]]
    ) -> str:
        """
        Group facts by source slug.

        Example:

        [source-a]
        - Fact 1
        - Fact 2
        """

        grouped = defaultdict(list)

        for slug, fact in facts:
            if not slug or not fact:
                continue

            fact = str(fact).strip()

            if fact and fact not in grouped[slug]:
                grouped[slug].append(fact)

        sections = []

        for slug in sorted(grouped):
            sections.append(f"[{slug}]")

            for fact in grouped[slug]:
                sections.append(f"- {fact}")

            sections.append("")

        return (
            "\n".join(sections).strip()
            or "None found."
        )

    # Facts from pages directly belonging to this topic.
    member_context = format_facts_by_source(
        member_facts
    )

    # Facts from other topics.
    related_context = format_facts_by_source(
        related_facts
    )

    # Format duplicate information.
    if duplicates:
        duplicate_lines = [
            f"- [{duplicate}] is a near-duplicate of [{canonical}]."
            for duplicate, canonical in sorted(duplicates)
        ]

        duplicate_context = "\n".join(duplicate_lines)
    else:
        duplicate_context = "None found."

    prompt = f"""
Compile a documentation wiki article for the following topic.

TOPIC:
{topic}

TOPIC DESCRIPTION:
{topic_description}

MEMBER FACTS:
These facts come from pages directly tagged with this topic.

{member_context}

RELATED FACTS:
These facts come from pages NOT directly tagged with this topic.
Use them to identify relevant information and conflicts across pages.

{related_context}

NEAR-DUPLICATE PAGES:
{duplicate_context}

INSTRUCTIONS:

1. Use ONLY the supplied facts.
2. Preserve exact API names, option names, defaults and version numbers.
3. Every factual bullet MUST end with its source slug in square brackets.
4. Do not invent APIs, examples, parameters or procedures.
5. Use related facts when they provide useful context or reveal conflicts.
6. Compare claims from different source pages.
7. If two sources disagree, explicitly report:

   CONFLICT: <claim A> [slug-a] vs <claim B> [slug-b]

8. Do not treat near-duplicate pages as independent confirmation.
9. If no conflicts are found, write "None found."
10. Include related topic IDs where relevant.

Write a complete Markdown article following the required structure
in the system instructions.
"""

    response = llm.chat(
        prompt=prompt,
        system=COMPILE_SYSTEM,
        tier="strong"
    )

    if isinstance(response, dict):
        response = (
            response.get("content")
            or response.get("text")
            or response.get("output")
            or ""
        )

    article = str(response).strip()

    if not article:
        raise ValueError(
            f"LLM returned an empty article for topic: {topic}"
        )

    return article


# -------------------------------------------------------------------
# Build the complete wiki
# -------------------------------------------------------------------

def build(limit: int | None = None) -> dict:
    pages = load_pages()[:limit] if limit else load_pages()

    llm.reset_usage()

    # 1. Enrich pages.
    notes = enrich(pages)

    # 2. Find near-duplicate pages.
    dup = find_near_duplicates(pages)

    print(
        f"  {len(dup)} near-duplicate pages "
        f"(e.g. {next(iter(dup.items()), None)})"
    )

    # 3. Collect all facts, excluding duplicate pages.
    all_facts = [
        (slug, fact)
        for slug, note in notes.items()
        if slug not in dup
        for fact in note["facts"]
    ]

    # Build BM25 index for cross-topic fact retrieval.
    fact_index = BM25([
        tokenize(fact)
        for _, fact in all_facts
    ])

    # 4. Group pages by topic.
    by_topic: dict[str, list[str]] = defaultdict(list)

    for slug, note in notes.items():
        for topic in note["topics"]:
            by_topic[topic].append(slug)

    # 5. Prepare compilation jobs.
    jobs = []

    for topic, slugs in sorted(by_topic.items()):
        # Facts directly belonging to this topic.
        members = [
            (slug, fact)
            for slug in slugs
            if slug not in dup
            for fact in notes[slug]["facts"]
        ]

        # Retrieve related facts using BM25.
        query = tokenize(
            TOPICS[topic]
            + " "
            + " ".join(
                fact for _, fact in members
            )[:1500]
        )

        related = [
            all_facts[i]
            for i, _ in fact_index.top(query, 40)
            if all_facts[i][0] not in slugs
        ][:15]

        # Duplicate pages associated with this topic.
        dups = [
            (duplicate, canonical)
            for duplicate, canonical in dup.items()
            if duplicate in slugs or canonical in slugs
        ]

        jobs.append(
            (topic, members, related, dups)
        )

    print(
        f"  compiling {len(jobs)} topic articles ..."
    )

    # 6. Compile all topic articles.
    articles = llm.pmap(
        lambda job: compile_topic(*job),
        jobs
    )

    # 7. Clean old wiki Markdown files.
    config.WIKI_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    for old in config.WIKI_DIR.glob("*.md"):
        old.unlink()

    # 8. Write topic articles and collect conflicts.
    lint = []

    for (topic, *_), article in zip(jobs, articles):
        output_path = config.WIKI_DIR / f"{topic}.md"

        output_path.write_text(
            article + "\n",
            encoding="utf-8"
        )

        lint += [
            f"- **{topic}**: {line.lstrip('- ').strip()}"
            for line in article.splitlines()
            if (
                "CONFLICT" in line.upper()
                and line.lstrip().startswith("-")
            )
        ]

    # 9. Generate wiki index.
    index = [
        "# Graph Nexus wiki — index",
        "",
        "## Topics",
        ""
    ]

    index += [
        f"- [{topic}]({topic}.md) — "
        f"{TOPICS[topic]} "
        f"({len(by_topic[topic])} pages)"
        for topic in sorted(by_topic)
    ]

    index += [
        "",
        "## Pages",
        ""
    ]

    index += [
        f"- {slug}: {note['summary']} "
        f"(topics: {', '.join(note['topics'])})"
        + (
            f" — duplicate of {dup[slug]}"
            if slug in dup
            else ""
        )
        for slug, note in sorted(notes.items())
    ]

    (config.WIKI_DIR / "index.md").write_text(
        "\n".join(index) + "\n",
        encoding="utf-8"
    )

    # 10. Write conflict lint report.
    (config.WIKI_DIR / "_lint.md").write_text(
        "# Lint: conflicts found while compiling\n\n"
        + ("\n".join(lint) or "None found.")
        + "\n",
        encoding="utf-8"
    )

    # 11. Collect usage statistics.
    usage = llm.reset_usage()

    stats = {
        "pages": len(pages),
        "topics": len(jobs),
        "duplicates": len(dup),
        "conflict_lines": len(lint),
        "calls": usage.calls,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "llm_seconds": round(usage.seconds, 1),
        "cost_usd": round(usage.cost_usd(), 4)
    }

    if limit:
        print(
            f"  WARNING: data/wiki now covers only {len(pages)} pages "
            "(smoke test, cost not recorded). "
            "Run `python -m kb.compile_wiki` without --limit "
            "before the benchmark."
        )
    else:
        _save_index_cost("wiki", stats)

    return stats


# -------------------------------------------------------------------
# Save indexing cost
# -------------------------------------------------------------------

def _save_index_cost(
    name: str,
    stats: dict
) -> None:
    path = config.OUT / "index_costs.json"

    data = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {}
    )

    data[name] = stats

    path.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8"
    )


# -------------------------------------------------------------------
# 4. Ask questions from compiled wiki
# -------------------------------------------------------------------

@lru_cache(maxsize=1)
def _wiki_retriever() -> Retriever:
    pages = []

    for path in sorted(config.WIKI_DIR.glob("*.md")):
        if path.name.startswith("_") or path.name == "index.md":
            continue

        text = path.read_text(encoding="utf-8")

        title = (
            re.search(r"^# (.+)$", text, re.M)
            or [None, path.stem]
        )[1]

        pages.append({
            "slug": f"wiki:{path.stem}",
            "title": title,
            "section": "wiki",
            "markdown": text
        })

    if not pages:
        raise SystemExit(
            "data/wiki is empty: "
            "run `python -m kb.compile_wiki` first"
        )

    return Retriever(
        [
            chunk
            for page in pages
            for chunk in heading_chunks(page)
        ],
        use_embeddings=False
    )


def answer(
    question: str,
    k: int = 6
) -> dict:
    """Answer a question using the compiled wiki."""

    chunks = _wiki_retriever().search(
        question,
        k
    )

    context = "\n\n".join(
        f"[{chunk['slug']}] {chunk['text']}"
        for chunk in chunks
    )

    known = {
        page["slug"]
        for page in load_pages()
    }

    cited = [
        slug
        for slug in re.findall(
            r"\[([a-z0-9][a-z0-9-]*)",
            context
        )
        if slug in known
    ]

    return {
        "answer": generate(question, context),
        "pages": list(dict.fromkeys(cited)),
        "wiki_pages": list(
            dict.fromkeys(
                chunk["slug"]
                for chunk in chunks
            )
        ),
        "context_tokens": llm.approx_tokens(context)
    }


# -------------------------------------------------------------------
# Main
# -------------------------------------------------------------------

if __name__ == "__main__":
    ap = argparse.ArgumentParser()

    ap.add_argument(
        "--limit",
        type=int,
        help="only the first N pages (smoke test)"
    )

    ap.add_argument(
        "--ask",
        help="answer a question from the compiled wiki"
    )

    args = ap.parse_args()

    if args.ask:
        out = answer(args.ask)

        print(
            out["answer"],
            "\n\nwiki:",
            ", ".join(out["wiki_pages"])
        )

        sys.exit()

    print(
        json.dumps(
            build(args.limit),
            indent=2
        )
    )

    print(
        f"Wrote {config.WIKI_DIR}/index.md, "
        "_lint.md and topic articles"
    )
