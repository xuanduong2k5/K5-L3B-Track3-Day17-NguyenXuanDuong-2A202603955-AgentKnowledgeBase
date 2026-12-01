"""Part 6 — GraphRAG: answer by walking the knowledge graph, not by ranking chunks.

    seeds     entities/symbols named in the question  +  pages BM25 likes best
    expand    breadth-first walk up to `hops`, skipping structural edges and hub nodes
    textualize  typed facts  "head -[REL]-> tail  (source; evidence)"  + best chunk per reached page

Global/community summaries (Edge et al., 2024) are a stretch goal; this is the *local* variant.

    python -m kb.graph_rag "Can I use the 3D view together with map mode?"
    python -m kb.graph_rag --related "map mode"
"""

from __future__ import annotations

import argparse
import re
from collections import Counter, defaultdict, deque
from functools import lru_cache

from . import llm
from .flat_rag import generate
from .graph_build import canon, load
from .retriever import get_retriever, tokenize


SKIP_RELATIONS = {
    "IN_SECTION",
    "NEXT",
    "MEMBER_OF"
}

HUB_DEGREE = 40
MAX_FACTS = 40
MAX_PAGES = 6


# ---------------------------------------------------------------------------
# Graph cache
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def graph():
    return load()


def _label(g, n: str) -> str:
    return g.nodes[n].get("label", n)


def _is_entity_node(data: dict) -> bool:
    """
    Return True for Symbol / Entity nodes.

    Entity types include:
    Feature, Method, Option, Event, Library, Mode,
    Component, Value.
    """

    node_type = data.get("type")

    return node_type in {
        "Symbol",
        "Entity",
        "Feature",
        "Method",
        "Option",
        "Event",
        "Library",
        "Mode",
        "Component",
        "Value"
    }


# ---------------------------------------------------------------------------
# Seeds
# ---------------------------------------------------------------------------

def seeds(
    question: str,
    g=None,
    k_pages: int = 3
) -> list[str]:
    """
    Return seed node IDs for the question, most specific first.

    1. Match Symbol / Entity labels in the question.
       - Match whole words.
       - Single-word labels must have length >= 4.
    2. Add pages of top-k_pages BM25 chunks.
       - Format: page:<slug>
    3. Remove duplicates.
    """

    g = g or graph()

    question_lower = question.lower()

    matched_entities = []

    # --------------------------------------------------------------
    # 1. Find entity labels mentioned in the question
    # --------------------------------------------------------------

    for node, data in g.nodes(data=True):
        if not _is_entity_node(data):
            continue

        label = str(data.get("label", "")).strip()

        if not label:
            continue

        normalized_label = canon(label)

        if not normalized_label:
            continue

        # Avoid noisy single-word matches.
        if (
            " " not in normalized_label
            and len(normalized_label) < 4
        ):
            continue

        # Match complete phrase / words.
        # For example:
        # "map mode" matches "map mode"
        # "layout" matches "layout"
        # "layout" does not match "layouts"
        pattern = (
            r"(?<![a-z0-9_])"
            + re.escape(normalized_label)
            + r"(?![a-z0-9_])"
        )

        if re.search(
            pattern,
            question_lower
        ):
            matched_entities.append(node)

    # More specific labels first:
    # longer labels are generally more specific.
    matched_entities.sort(
        key=lambda node: (
            -len(canon(_label(g, node))),
            canon(_label(g, node)),
            node
        )
    )

    result = []
    seen = set()

    for node in matched_entities:
        if node not in seen:
            result.append(node)
            seen.add(node)

    # --------------------------------------------------------------
    # 2. Retrieve BM25 page seeds
    # --------------------------------------------------------------

    chunks = get_retriever().search(
        question,
        k_pages
    )

    for chunk in chunks:
        slug = chunk.get("slug")

        if not slug:
            continue

        page_node = f"page:{slug}"

        # Only add page nodes that exist in the graph.
        if page_node not in g:
            continue

        if page_node not in seen:
            result.append(page_node)
            seen.add(page_node)

    return result


# ---------------------------------------------------------------------------
# Expand
# ---------------------------------------------------------------------------

def expand(
    g,
    start: list[str],
    hops: int = 2
) -> tuple[set[str], list[tuple]]:
    """
    Breadth-first traversal from seed nodes.

    - Traverse outgoing and incoming edges.
    - Ignore SKIP_RELATIONS.
    - Stop after `hops`.
    - A node with total degree > HUB_DEGREE may be reached,
      but is not expanded further.
    - Seeds are always expanded.
    - Each graph edge is returned once.

    Returns:
        (visited_nodes, traversed_edges)

    traversed_edges:
        [(u, v, data), ...]
    """

    if not start or hops < 0:
        return set(start or []), []

    # --------------------------------------------------------------
    # 1. Initialize BFS
    # --------------------------------------------------------------

    seeds_set = set(start)

    visited = set(start)

    queue = deque(
        (node, 0)
        for node in start
        if node in g
    )

    traversed_edges = []

    # For MultiDiGraph, use edge keys to distinguish parallel edges.
    seen_edges = set()

    # --------------------------------------------------------------
    # 2. BFS
    # --------------------------------------------------------------

    while queue:
        current, depth = queue.popleft()

        if current not in g:
            continue

        # Do not expand beyond the hop limit.
        if depth >= hops:
            continue

        # Seeds are always expanded.
        # Other high-degree nodes are not expanded.
        if (
            current not in seeds_set
            and g.degree(current) > HUB_DEGREE
        ):
            continue

        # ----------------------------------------------------------
        # Collect outgoing and incoming edges.
        # Include edge keys so parallel edges are preserved.
        # ----------------------------------------------------------

        incident_edges = []

        for u, v, key, data in g.out_edges(
            current,
            keys=True,
            data=True
        ):
            incident_edges.append(
                (u, v, key, data, v)
            )

        for u, v, key, data in g.in_edges(
            current,
            keys=True,
            data=True
        ):
            incident_edges.append(
                (u, v, key, data, u)
            )

        # ----------------------------------------------------------
        # Process edges
        # ----------------------------------------------------------

        for u, v, key, data, neighbour in incident_edges:

            relation = data.get("relation")

            # Ignore structural relations.
            if relation in SKIP_RELATIONS:
                continue

            edge_id = (u, v, key)

            if edge_id not in seen_edges:
                seen_edges.add(edge_id)

                traversed_edges.append(
                    (u, v, data)
                )

            # Visit neighbour.
            if neighbour not in visited:
                visited.add(neighbour)

                queue.append(
                    (neighbour, depth + 1)
                )

    return visited, traversed_edges


# ---------------------------------------------------------------------------
# Textualize helpers
# ---------------------------------------------------------------------------

def _edge_score(
    d: dict,
    question_tokens: set[str],
    g,
    u,
    v
) -> float:
    """
    Prefer semantic LLM edges and edges whose endpoints
    share words with the question.
    """

    words = set(
        tokenize(
            _label(g, u)
            + " "
            + _label(g, v)
        )
    )

    layer_score = {
        "llm": 3.0,
        "derived": 1.0
    }.get(
        d.get("layer"),
        0.5
    )

    return (
        layer_score
        + len(words & question_tokens)
    )


def _edge_identity(u, v, d: dict) -> tuple:
    """
    Build a stable identity for an edge to avoid duplicate facts.
    """

    return (
        u,
        v,
        d.get("relation"),
        d.get("layer"),
        d.get("source"),
        d.get("evidence"),
        d.get("weight")
    )


def _edge_source_slug(
    d: dict,
    g,
    u,
    v
) -> str | None:
    """
    Resolve the page slug supporting an edge.
    """

    source = d.get("source")

    if (
        isinstance(source, str)
        and source
        and source != "api"
        and source != "similar"
    ):
        return source

    # For page-to-page edges, infer the source page.
    if str(u).startswith("page:"):
        return str(u).removeprefix("page:")

    if str(v).startswith("page:"):
        return str(v).removeprefix("page:")

    return None


# ---------------------------------------------------------------------------
# Textualize
# ---------------------------------------------------------------------------

def textualize(
    g,
    question: str,
    nodes: set[str],
    edges: list[tuple]
) -> tuple[str, list[str]]:
    """
    Turn the subgraph into LLM context.

    Returns:
        (context_text, page_slugs_used)

    Facts:
        - Keep LLM-layer edges.
        - Keep RELATED / LINKS_TO / MENTIONS edges.
        - Rank using _edge_score.
        - Keep top MAX_FACTS.

    Passages:
        - Only use reached Page nodes.
        - Rank pages by the number of kept facts citing them.
        - Keep MAX_PAGES.
        - Attach the best BM25 chunk from each page.
    """

    question_tokens = set(
        tokenize(question)
    )

    # --------------------------------------------------------------
    # 1. Select relevant edges
    # --------------------------------------------------------------

    allowed_relations = {
        "RELATED",
        "LINKS_TO",
        "MENTIONS"
    }

    ranked_facts = []

    seen_facts = set()

    for u, v, data in edges:

        if u not in nodes or v not in nodes:
            continue

        relation = data.get("relation")
        layer = data.get("layer")

        # Keep all LLM-layer edges.
        # Also keep selected deterministic/derived edges.
        if (
            layer != "llm"
            and relation not in allowed_relations
        ):
            continue

        # Avoid structural and irrelevant edges.
        if relation in SKIP_RELATIONS:
            continue

        identity = _edge_identity(u, v, data)

        if identity in seen_facts:
            continue

        seen_facts.add(identity)

        source_slug = _edge_source_slug(
            data,
            g,
            u,
            v
        )

        if not source_slug:
            continue

        score = _edge_score(
            data,
            question_tokens,
            g,
            u,
            v
        )

        ranked_facts.append({
            "u": u,
            "v": v,
            "data": data,
            "score": score,
            "source": source_slug
        })

    # Sort by descending relevance.
    ranked_facts.sort(
        key=lambda item: (
            -item["score"],
            item["source"],
            item["u"],
            item["v"]
        )
    )

    # Keep top MAX_FACTS.
    kept_facts = ranked_facts[:MAX_FACTS]

    # --------------------------------------------------------------
    # 2. Format facts
    # --------------------------------------------------------------

    fact_lines = []

    # Number of kept facts citing each page.
    page_fact_counts = Counter()

    for item in kept_facts:
        u = item["u"]
        v = item["v"]
        data = item["data"]
        source_slug = item["source"]

        head = _label(g, u)
        tail = _label(g, v)

        relation = data.get(
            "relation",
            "RELATED"
        )

        line = (
            f"{head} -[{relation}]-> {tail}"
            f" [{source_slug}]"
        )

        evidence = data.get("evidence")

        if evidence:
            evidence = str(evidence).strip()

            line += f' "{evidence}"'

        fact_lines.append(line)

        page_fact_counts[source_slug] += 1

    # --------------------------------------------------------------
    # 3. Find reached Page nodes
    # --------------------------------------------------------------

    reached_pages = {
        node
        for node in nodes
        if (
            node in g
            and g.nodes[node].get("type") == "Page"
        )
    }

    reached_slugs = {
        node.removeprefix("page:")
        for node in reached_pages
    }

    # --------------------------------------------------------------
    # 4. Retrieve BM25 chunks
    # --------------------------------------------------------------

    # Retrieve enough chunks to find the best chunk
    # belonging to each reached page.
    retriever = get_retriever()

    candidate_chunks = retriever.search(
        question,
        1000
    )

    # Group chunks by page slug.
    chunks_by_slug = defaultdict(list)

    for chunk in candidate_chunks:
        slug = chunk.get("slug")

        if slug not in reached_slugs:
            continue

        chunks_by_slug[slug].append(chunk)

    # The retriever returns chunks in relevance order.
    # Therefore the first chunk for each slug is its best chunk.
    best_chunks = {
        slug: chunks[0]
        for slug, chunks in chunks_by_slug.items()
        if chunks
    }

    # --------------------------------------------------------------
    # 5. Rank pages
    # --------------------------------------------------------------

    # Prefer pages cited by more kept facts.
    # When counts tie, preserve BM25 result order.
    bm25_rank = {
        slug: index
        for index, slug in enumerate(
            dict.fromkeys(
                chunk.get("slug")
                for chunk in candidate_chunks
                if chunk.get("slug") in reached_slugs
            )
        )
    }

    ranked_pages = sorted(
        best_chunks,
        key=lambda slug: (
            -page_fact_counts.get(slug, 0),
            bm25_rank.get(slug, 10**9),
            slug
        )
    )

    selected_slugs = ranked_pages[:MAX_PAGES]

    # --------------------------------------------------------------
    # 6. Format passages
    # --------------------------------------------------------------

    passage_lines = []

    for slug in selected_slugs:
        chunk = best_chunks[slug]

        text = str(
            chunk.get("text", "")
        ).strip()

        if not text:
            continue

        passage_lines.append(
            f"[{slug}] {text}"
        )

    # --------------------------------------------------------------
    # 7. Combine graph facts and passages
    # --------------------------------------------------------------

    sections = []

    if fact_lines:
        sections.append(
            "## Graph facts\n"
            + "\n".join(
                f"- {line}"
                for line in fact_lines
            )
        )

    if passage_lines:
        sections.append(
            "## Documentation passages\n"
            + "\n\n".join(passage_lines)
        )

    if not sections:
        context = (
            "No relevant graph facts or documentation passages "
            "were retrieved for this question."
        )
    else:
        context = "\n\n".join(sections)

    return context, selected_slugs


# ---------------------------------------------------------------------------
# Answer
# ---------------------------------------------------------------------------

def answer(
    question: str,
    hops: int = 2,
    hybrid: bool = False
) -> dict:
    """
    GraphRAG answer.

    hybrid=True also appends the flat-RAG top-4 chunks.
    """

    g = graph()

    start = seeds(
        question,
        g
    )

    nodes, edges = expand(
        g,
        start,
        hops
    )

    context, pages = textualize(
        g,
        question,
        nodes,
        edges
    )

    # --------------------------------------------------------------
    # Optional hybrid retrieval
    # --------------------------------------------------------------

    if hybrid:
        extra = [
            chunk
            for chunk in get_retriever().search(
                question,
                4
            )
            if chunk["slug"] not in pages
        ]

        if extra:
            extra_context = "\n\n".join(
                f"[{chunk['slug']}] {chunk['text']}"
                for chunk in extra
            )

            context += (
                "\n\n## Additional flat-RAG passages\n"
                + extra_context
            )

            pages += list(
                dict.fromkeys(
                    chunk["slug"]
                    for chunk in extra
                )
            )

    # --------------------------------------------------------------
    # Generate final answer
    # --------------------------------------------------------------

    response = generate(
        question,
        context
    )

    return {
        "answer": response,
        "pages": pages,
        "seeds": start[:10],
        "subgraph": {
            "nodes": len(nodes),
            "edges": len(edges)
        },
        "context_tokens": llm.approx_tokens(context)
    }


# ---------------------------------------------------------------------------
# Related entities
# ---------------------------------------------------------------------------

def related(
    entity: str,
    g=None
) -> list[str]:
    """
    Return every semantic LLM-layer edge touching an entity.
    """

    g = g or graph()

    key = canon(entity)

    nodes = [
        node
        for node, data in g.nodes(data=True)
        if canon(data.get("label", "")) == key
    ]

    output = []

    for node in nodes:

        # Outgoing semantic edges.
        outgoing = g.out_edges(
            node,
            data=True
        )

        # Incoming semantic edges.
        incoming = g.in_edges(
            node,
            data=True
        )

        for u, v, data in (
            list(outgoing) + list(incoming)
        ):
            if data.get("layer") != "llm":
                continue

            output.append(
                f"{_label(g, u)} "
                f"-[{data['relation']}]-> "
                f"{_label(g, v)} "
                f"[{data['source']}]"
            )

    return sorted(set(output))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    ap = argparse.ArgumentParser()

    ap.add_argument(
        "question",
        nargs="*"
    )

    ap.add_argument(
        "--related"
    )

    ap.add_argument(
        "--hybrid",
        action="store_true"
    )

    args = ap.parse_args()

    if args.related:
        print(
            "\n".join(
                related(args.related)
            )
            or "(no semantic edges: did you build with the LLM layer?)"
        )

    else:
        question = (
            " ".join(args.question)
            or "Can I use the 3D view together with map mode?"
        )

        output = answer(
            question,
            hybrid=args.hybrid
        )

        print(
            output["answer"],
            "\n\npages:",
            ", ".join(output["pages"])
        )

        print(
            "seeds:",
            output["seeds"],
            "| subgraph:",
            output["subgraph"]
        )
