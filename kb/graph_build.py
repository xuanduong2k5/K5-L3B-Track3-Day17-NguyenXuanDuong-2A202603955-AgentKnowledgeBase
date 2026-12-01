"""Part 5 — Build a knowledge graph in three layers.

  (a) deterministic  free, exact, from crawl metadata (no LLM):
        Page -IN_SECTION-> Section        Page -NEXT-> Page        Page -LINKS_TO-> Page
        Page -MENTIONS-> Symbol           Symbol -MEMBER_OF-> Object (Chart.load -> Chart)
  (b) llm            ontology-constrained triple extraction, one call per page (strong model):
        only ENTITY_TYPES and RELATIONS below are accepted; every triple must carry an evidence
        quote that really occurs in the page (cheap anti-hallucination check)
  (c) derived        computed from (a)+(b): Entity -MENTIONED_IN-> Page, Page -RELATED-> Page
  (stretch) similar  Entity -SIMILAR_TO-> Entity of the same type that co-occur on the same pages

    python -m kb.graph_build --no-llm      # layer (a) only, instant
    python -m kb.graph_build               # all layers (~110 strong calls, cached)

Outputs: out/graph.json (node-link), out/graph.graphml (Gephi/yEd), out/triples.jsonl.
"""


from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from itertools import combinations

import networkx as nx

from . import config, llm
from .crawl import load_pages


ENTITY_TYPES = [
    "Feature", "Method", "Option", "Event",
    "Library", "Mode", "Component", "Value",
]

RELATIONS = {
    "REQUIRES": "X needs Y to work (dependency, prerequisite, call order)",
    "CONFIGURED_BY": "X is controlled or enabled by option/method Y",
    "DEFAULT_IS": "the default value or behaviour of X is Y",
    "ALTERNATIVE_TO": "Y can be used instead of X",
    "REPLACED_BY": "X was removed or deprecated and Y replaces it",
    "INCOMPATIBLE_WITH": "X does not work together with Y, or is ignored while Y is active",
    "IGNORES": "X does not take Y into account",
    "PART_OF": "X is a sub-feature or component of Y",
}

TRIPLE_FILE = config.OUT / "triples.jsonl"

EXTRACT_SYSTEM = f"""You extract a knowledge graph from one page of the Graph Nexus JavaScript SDK docs.

Allowed entity types: {", ".join(ENTITY_TYPES)}.

Allowed relations (use ONLY these):
{chr(10).join(f"- {r}: {d}" for r, d in RELATIONS.items())}

Reply with a JSON array and nothing else. Each item:
{{
  "head": "...",
  "head_type": "...",
  "relation": "...",
  "tail": "...",
  "tail_type": "...",
  "evidence": "<verbatim quote from the page, at most 25 words>"
}}

Rules:
- At most 12 triples, most important first.
- Use canonical names.
- API calls as written in the docs without parentheses (chart.layout, GraphNexus.mode).
- Options by name (selfLinks).
- Features by their page name (map mode, 3D view, PDF export).
- Skip anything not stated on the page.
"""


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def canon(name: str) -> str:
    """Normalize an entity name to a stable node key."""
    name = str(name or "")
    name = re.sub(r"[`'\"]", "", name).strip()
    name = re.sub(r"\(.*?\)$", "", name).strip()
    return re.sub(r"\s+", " ", name).lower()


def evidence_ok(
    evidence: str,
    page_text: str,
    min_overlap: float = 0.7,
) -> bool:
    """Check whether evidence is supported by the page text."""
    norm = lambda s: re.sub(r"\s+", " ", str(s).lower()).strip()

    ev = norm(evidence)
    page = norm(page_text)

    if len(ev) < 8:
        return False

    if ev in page:
        return True

    words = re.findall(r"[a-z0-9.]+", ev)
    page_words = set(re.findall(r"[a-z0-9.]+", page))

    if not words:
        return False

    overlap = sum(word in page_words for word in words) / len(words)
    return overlap >= min_overlap


def _page_text(page: dict) -> str:
    """Get the textual content of a page from common crawler field names."""
    for key in ("markdown", "content", "text", "body", "html"):
        value = page.get(key)

        if isinstance(value, str) and value.strip():
            return value

    return ""


def _page_slug(page: dict) -> str:
    return str(page.get("slug", "")).strip()


def _page_title(page: dict) -> str:
    return str(
        page.get("title")
        or page.get("name")
        or page.get("slug")
        or "Untitled"
    ).strip()


def _page_section(page: dict) -> str:
    section = page.get("section") or page.get("category") or "general"

    if isinstance(section, dict):
        section = (
            section.get("name")
            or section.get("title")
            or section.get("slug")
            or "general"
        )

    return str(section).strip() or "general"


def _add_edge(
    g: nx.MultiDiGraph,
    source_node,
    target_node,
    relation: str,
    layer: str,
    **attrs,
) -> None:
    """Add an edge while avoiding duplicate equivalent edges."""
    for _, _, data in g.edges(source_node, data=True):
        if (
            data.get("_target") == target_node
            and data.get("relation") == relation
            and data.get("layer") == layer
        ):
            return

    g.add_edge(
        source_node,
        target_node,
        relation=relation,
        layer=layer,
        _target=target_node,
        **attrs,
    )


def _extract_api_symbols(markdown: str) -> set[str]:
    """Extract API-like identifiers from Markdown inline code."""
    symbols = set()

    if not markdown:
        return symbols

    for match in re.findall(r"`([^`]+)`", markdown):
        candidate = match.strip()

        # Ignore code fragments that are clearly not API names.
        if not candidate or len(candidate) > 120:
            continue

        candidate = re.sub(r"\(.*$", "", candidate).strip()

        if not candidate:
            continue

        # Method/property access: Chart.layout, chart.addNode, etc.
        if re.fullmatch(
            r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+",
            candidate,
        ):
            symbols.add(candidate)
            continue

        # Class or constructor names.
        if re.fullmatch(r"[A-Z][A-Za-z0-9_$]*", candidate):
            symbols.add(candidate)

    return symbols


def _metadata_symbols(page: dict) -> list:
    """Read symbols from crawler metadata."""
    symbols = page.get("symbols", [])

    if isinstance(symbols, str):
        return [symbols]

    if isinstance(symbols, dict):
        return list(symbols.keys())

    if isinstance(symbols, (list, tuple, set)):
        return list(symbols)

    return []


def _symbol_name(item) -> str:
    """Support string and dictionary symbol metadata."""
    if isinstance(item, str):
        return item.strip()

    if isinstance(item, dict):
        for key in ("name", "symbol", "label", "qualified_name"):
            value = item.get(key)

            if isinstance(value, str) and value.strip():
                return value.strip()

    return ""


def _object_name(symbol: str) -> str | None:
    """Get parent object from a dotted API symbol."""
    symbol = str(symbol).strip()

    if "." not in symbol:
        return None

    parent = symbol.rsplit(".", 1)[0].strip()

    if not parent:
        return None

    return parent


def _resolve_target_slug(target, slug_map: dict, url_map: dict) -> str | None:
    """Resolve a link target to an existing page slug."""
    if isinstance(target, dict):
        target = (
            target.get("slug")
            or target.get("url")
            or target.get("href")
            or target.get("path")
            or target.get("target")
        )

    if not isinstance(target, str):
        return None

    target = target.strip()

    if not target:
        return None

    if target in slug_map:
        return target

    # Remove URL fragment and query string.
    clean = target.split("#", 1)[0].split("?", 1)[0].strip()

    if clean in slug_map:
        return clean

    if clean in url_map:
        return url_map[clean]

    clean = clean.rstrip("/")

    if clean in slug_map:
        return clean

    # Try matching the final URL path.
    path = clean.split("/")[-1]

    if path in slug_map:
        return path

    return None


def _parse_json_array(response) -> list:
    """Parse a JSON array from an LLM response."""
    if isinstance(response, list):
        return response

    if isinstance(response, dict):
        for key in ("triples", "data", "results", "items"):
            value = response.get(key)

            if isinstance(value, list):
                return value

        return []

    if not isinstance(response, str):
        return []

    text = response.strip()

    # Remove Markdown code fences.
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)

    try:
        result = json.loads(text)

        if isinstance(result, list):
            return result

        if isinstance(result, dict):
            for key in ("triples", "data", "results", "items"):
                value = result.get(key)

                if isinstance(value, list):
                    return value

        return []
    except json.JSONDecodeError:
        pass

    # Recover the first JSON array from surrounding text.
    start = text.find("[")
    end = text.rfind("]")

    if start == -1 or end <= start:
        return []

    try:
        result = json.loads(text[start:end + 1])
        return result if isinstance(result, list) else []
    except json.JSONDecodeError:
        return []


# ---------------------------------------------------------------------
# (a) Deterministic layer
# ---------------------------------------------------------------------

def deterministic_layer(
    g: nx.MultiDiGraph,
    pages: list[dict],
) -> None:
    """
    Add Page, Section, Symbol and Object nodes.

    Relations:
      Page -> Section : IN_SECTION
      Page -> Page    : NEXT
      Page -> Page    : LINKS_TO
      Page -> Symbol  : MENTIONS
      Symbol -> Object: MEMBER_OF
    """
    valid_pages = {
        _page_slug(page): page
        for page in pages
        if _page_slug(page)
    }

    slug_map = set(valid_pages)
    url_map = {}

    # Build URL-to-slug lookup.
    for slug, page in valid_pages.items():
        for key in ("url", "href", "canonical_url", "path"):
            value = page.get(key)

            if isinstance(value, str) and value.strip():
                url_map[value.strip()] = slug
                url_map[value.strip().rstrip("/")] = slug

    # -------------------------------------------------------------
    # 1. Create Page and Section nodes.
    # -------------------------------------------------------------
    for slug, page in valid_pages.items():
        title = _page_title(page)
        section = _page_section(page)

        page_id = f"page:{slug}"
        section_id = f"section:{canon(section)}"

        g.add_node(
            page_id,
            type="Page",
            label=title,
            title=title,
            slug=slug,
            section=section,
        )

        g.add_node(
            section_id,
            type="Section",
            label=section,
        )

        _add_edge(
            g,
            page_id,
            section_id,
            relation="IN_SECTION",
            layer="deterministic",
            source=slug,
        )

    # -------------------------------------------------------------
    # 2. NEXT edges following the input page order.
    # -------------------------------------------------------------
    ordered_slugs = list(valid_pages.keys())

    for current_slug, next_slug in zip(
        ordered_slugs,
        ordered_slugs[1:],
    ):
        _add_edge(
            g,
            f"page:{current_slug}",
            f"page:{next_slug}",
            relation="NEXT",
            layer="deterministic",
            source=current_slug,
        )

    # -------------------------------------------------------------
    # 3. LINKS_TO edges.
    # -------------------------------------------------------------
    for slug, page in valid_pages.items():
        page_id = f"page:{slug}"

        links = (
            page.get("links")
            or page.get("out_links")
            or page.get("internal_links")
            or []
        )

        if isinstance(links, (str, dict)):
            links = [links]

        if not isinstance(links, (list, tuple, set)):
            continue

        for link in links:
            target_slug = _resolve_target_slug(
                link,
                slug_map,
                url_map,
            )

            if not target_slug or target_slug == slug:
                continue

            _add_edge(
                g,
                page_id,
                f"page:{target_slug}",
                relation="LINKS_TO",
                layer="deterministic",
                source=slug,
            )

    # -------------------------------------------------------------
    # 4. Symbol and Object nodes.
    #    Combine Markdown extraction and page metadata.
    # -------------------------------------------------------------
    for slug, page in valid_pages.items():
        page_id = f"page:{slug}"
        markdown = _page_text(page)

        symbols = set(_extract_api_symbols(markdown))

        for item in _metadata_symbols(page):
            name = _symbol_name(item)

            if name:
                symbols.add(name)

        for symbol in sorted(symbols):
            symbol = symbol.strip()

            if not symbol:
                continue

            symbol_id = f"sym:{symbol}"
            symbol_key = canon(symbol)

            g.add_node(
                symbol_id,
                type="Symbol",
                label=symbol,
            )

            _add_edge(
                g,
                page_id,
                symbol_id,
                relation="MENTIONS",
                layer="deterministic",
                source=slug,
            )

            # Create parent Object for dotted API symbols.
            parent = _object_name(symbol)

            if parent:
                object_id = f"obj:{parent}"

                g.add_node(
                    object_id,
                    type="Object",
                    label=parent,
                )

                _add_edge(
                    g,
                    symbol_id,
                    object_id,
                    relation="MEMBER_OF",
                    layer="deterministic",
                    source="api",
                )


# ---------------------------------------------------------------------
# (b) LLM extraction layer
# ---------------------------------------------------------------------

def extract_triples(page: dict) -> list[dict]:
    """
    Extract valid knowledge graph triples from one page.

    A triple is accepted only if:
      - head and tail are non-empty;
      - relation belongs to RELATIONS;
      - evidence is supported by the page;
      - unknown entity types are normalized to Feature.
    """
    slug = _page_slug(page)
    title = _page_title(page)
    page_text = _page_text(page)

    if not slug or not page_text.strip():
        return []

    prompt = f"""
Page slug: {slug}
Page title: {title}

Page content:
---
{page_text}
---

Extract up to 12 important knowledge graph triples.

Return ONLY a JSON array.
Each item must contain:
- head
- head_type
- relation
- tail
- tail_type
- evidence

Evidence must be a short verbatim quote from the page.
Do not infer facts that are not explicitly stated.
"""

    response = llm.chat(
        prompt=prompt,
        system=EXTRACT_SYSTEM,
        tier="strong",
        max_tokens=2500,
    )

    rows = _parse_json_array(response)

    valid = []
    seen = set()

    for row in rows:
        if not isinstance(row, dict):
            continue

        head = str(row.get("head") or "").strip()
        tail = str(row.get("tail") or "").strip()
        relation = str(row.get("relation") or "").strip().upper()
        evidence = str(row.get("evidence") or "").strip()

        if not head or not tail or not evidence:
            continue

        if relation not in RELATIONS:
            continue

        if not evidence_ok(evidence, page_text):
            continue

        head_type = str(row.get("head_type") or "Feature").strip()
        tail_type = str(row.get("tail_type") or "Feature").strip()

        if head_type not in ENTITY_TYPES:
            head_type = "Feature"

        if tail_type not in ENTITY_TYPES:
            tail_type = "Feature"

        # Prevent duplicate triples.
        key = (
            canon(head),
            relation,
            canon(tail),
        )

        if key in seen:
            continue

        seen.add(key)

        valid.append({
            "head": head,
            "head_type": head_type,
            "relation": relation,
            "tail": tail,
            "tail_type": tail_type,
            "evidence": evidence,
            "source": slug,
        })

        if len(valid) >= 12:
            break

    return valid


def llm_layer(
    g: nx.MultiDiGraph,
    pages: list[dict],
) -> list[dict]:
    """Add LLM-extracted entity and relation edges, using cached triples."""
    config.OUT.mkdir(parents=True, exist_ok=True)

    cached: dict[str, list] = {}

    if TRIPLE_FILE.exists():
        for line in TRIPLE_FILE.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue

            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue

            source = row.get("source")

            if source:
                cached.setdefault(source, []).append(row)

        done_file = config.OUT / "triples_done.json"

        if done_file.exists():
            done = set(json.loads(done_file.read_text(encoding="utf-8")))
        else:
            done = set(cached)
    else:
        done = set()

    todo = [
        page
        for page in pages
        if _page_slug(page) not in done
    ]

    if todo:
        print(
            f"  extracting triples from {len(todo)} pages "
            f"with {config.WORKERS} workers ..."
        )

        with TRIPLE_FILE.open("a", encoding="utf-8") as file:
            for page, triples in zip(
                todo,
                llm.imap(extract_triples, todo),
            ):
                slug = _page_slug(page)

                cached[slug] = triples
                done.add(slug)

                for triple in triples:
                    file.write(
                        json.dumps(triple, ensure_ascii=False) + "\n"
                    )

        (config.OUT / "triples_done.json").write_text(
            json.dumps(sorted(done), ensure_ascii=False),
            encoding="utf-8",
        )

    # Reuse deterministic Symbol nodes when names match.
    symbols = {
        canon(data.get("label", "")): node
        for node, data in g.nodes(data=True)
        if data.get("type") == "Symbol"
    }

    triples = [
        triple
        for page in pages
        for triple in cached.get(_page_slug(page), [])
    ]

    for triple in triples:
        ids = []

        for name, entity_type in (
            (triple["head"], triple["head_type"]),
            (triple["tail"], triple["tail_type"]),
        ):
            key = canon(name)

            node_id = symbols.get(key) or f"ent:{key}"

            if node_id not in g:
                g.add_node(
                    node_id,
                    type=entity_type,
                    label=name,
                )

            ids.append(node_id)

        g.add_edge(
            ids[0],
            ids[1],
            relation=triple["relation"],
            layer="llm",
            source=triple["source"],
            evidence=triple["evidence"],
        )

    return triples


# ---------------------------------------------------------------------
# (c) Derived layer
# ---------------------------------------------------------------------

def derived_layer(
    g: nx.MultiDiGraph,
    min_shared: int = 2,
) -> None:
    """
    Add computed graph relationships.

    1. Entity -MENTIONED_IN-> Page:
       Create an edge for both endpoints of every LLM edge.

    2. Page -RELATED-> Page:
       Create bidirectional edges when two pages share at least
       min_shared Symbol/Entity neighbours.

    Concepts are collected from BOTH:
       - Page -MENTIONS-> Entity
       - Entity -MENTIONED_IN-> Page
    """
    if min_shared < 1:
        min_shared = 1

    # -------------------------------------------------------------
    # 1. MENTIONED_IN edges from LLM triples.
    # -------------------------------------------------------------
    mentioned_pairs = set()

    llm_edges = list(g.edges(data=True))

    for source_node, target_node, data in llm_edges:
        if data.get("layer") != "llm":
            continue

        source_slug = data.get("source")

        if not source_slug:
            continue

        page_id = f"page:{source_slug}"

        if page_id not in g:
            continue

        for entity_node in (source_node, target_node):
            entity_type = g.nodes[entity_node].get("type")

            if entity_type in ("Page", "Section", "Object"):
                continue

            pair = (entity_node, page_id)

            if pair in mentioned_pairs:
                continue

            mentioned_pairs.add(pair)

            g.add_edge(
                entity_node,
                page_id,
                relation="MENTIONED_IN",
                layer="derived",
                source=source_slug,
            )

    # -------------------------------------------------------------
    # 2. Build page -> concept sets.
    #    IMPORTANT: include MENTIONS and MENTIONED_IN.
    # -------------------------------------------------------------
    page_concepts = defaultdict(set)

    for source_node, target_node, data in g.edges(data=True):
        relation = data.get("relation")

        if relation == "MENTIONS":
            # Page -> Symbol / Entity
            if (
                source_node in g
                and target_node in g
                and g.nodes[source_node].get("type") == "Page"
            ):
                page_concepts[source_node].add(target_node)

        elif relation == "MENTIONED_IN":
            # Symbol / Entity -> Page
            if (
                source_node in g
                and target_node in g
                and g.nodes[target_node].get("type") == "Page"
            ):
                page_concepts[target_node].add(source_node)

    # -------------------------------------------------------------
    # 3. Find pages sharing concepts.
    # -------------------------------------------------------------
    pages = sorted(page_concepts.keys())

    for page_a, page_b in combinations(pages, 2):
        shared = page_concepts[page_a] & page_concepts[page_b]
        weight = len(shared)

        if weight < min_shared:
            continue

        slug_a = g.nodes[page_a].get("slug", page_a.removeprefix("page:"))
        slug_b = g.nodes[page_b].get("slug", page_b.removeprefix("page:"))

        # Both directions.
        g.add_edge(
            page_a,
            page_b,
            relation="RELATED",
            layer="derived",
            weight=weight,
            shared_concepts=sorted(shared),
            source=slug_a,
        )

        g.add_edge(
            page_b,
            page_a,
            relation="RELATED",
            layer="derived",
            weight=weight,
            shared_concepts=sorted(shared),
            source=slug_b,
        )


# ---------------------------------------------------------------------
# (d) Similarity layer - stretch goal
# ---------------------------------------------------------------------

def similar_layer(
    g: nx.MultiDiGraph,
    min_jaccard: float = 0.5,
    min_pages: int = 3,
) -> int:
    """
    Add SIMILAR_TO edges between concepts of the same type.

    Similarity is computed using the Jaccard coefficient of the
    page sets in which each concept appears.

    Returns the number of similar pairs.
    """
    if not 0 <= min_jaccard <= 1:
        raise ValueError("min_jaccard must be between 0 and 1")

    if min_pages < 1:
        min_pages = 1

    concept_pages = defaultdict(set)

    # Page -MENTIONS-> Concept
    for source_node, target_node, data in g.edges(data=True):
        if data.get("relation") != "MENTIONS":
            continue

        if (
            source_node in g
            and target_node in g
            and g.nodes[source_node].get("type") == "Page"
        ):
            concept_pages[target_node].add(source_node)

    # Concept -MENTIONED_IN-> Page
    for source_node, target_node, data in g.edges(data=True):
        if data.get("relation") != "MENTIONED_IN":
            continue

        if (
            source_node in g
            and target_node in g
            and g.nodes[target_node].get("type") == "Page"
        ):
            concept_pages[source_node].add(target_node)

    # Only Symbol and Entity-like nodes.
    groups = defaultdict(list)

    for node, pages in concept_pages.items():
        node_type = g.nodes[node].get("type")

        if node_type in ("Page", "Section", "Object"):
            continue

        if len(pages) < min_pages:
            continue

        groups[node_type].append(node)

    pair_count = 0

    for node_type, nodes in groups.items():
        for node_a, node_b in combinations(sorted(nodes), 2):
            pages_a = concept_pages[node_a]
            pages_b = concept_pages[node_b]

            union = pages_a | pages_b
            intersection = pages_a & pages_b

            if not union:
                continue

            jaccard = len(intersection) / len(union)

            if jaccard < min_jaccard:
                continue

            weight = round(jaccard, 2)

            g.add_edge(
                node_a,
                node_b,
                relation="SIMILAR_TO",
                layer="similar",
                weight=weight,
                source="similar",
            )

            g.add_edge(
                node_b,
                node_a,
                relation="SIMILAR_TO",
                layer="similar",
                weight=weight,
                source="similar",
            )

            pair_count += 1

    return pair_count


# ---------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------

def build(
    use_llm: bool = True,
    limit: int | None = None,
    similar: bool = False,
) -> tuple[nx.MultiDiGraph, dict]:

    pages = load_pages()

    if limit:
        pages = pages[:limit]

    g = nx.MultiDiGraph()

    llm.reset_usage()

    deterministic_layer(g, pages)

    if use_llm:
        llm_layer(g, pages)

    derived_layer(g)

    if similar:
        similar_layer(g)

    usage = llm.reset_usage()

    save(g)

    stats = {
        "nodes": g.number_of_nodes(),
        "edges": g.number_of_edges(),
        "node_types": dict(
            Counter(
                data.get("type")
                for _, data in g.nodes(data=True)
            ).most_common()
        ),
        "relations": dict(
            Counter(
                data["relation"]
                for _, _, data in g.edges(data=True)
                if "relation" in data
            ).most_common()
        ),
        "calls": usage.calls,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "llm_seconds": round(usage.seconds, 1),
        "cost_usd": round(usage.cost_usd(), 4),
    }

    if use_llm and not limit:
        from .compile_wiki import _save_index_cost

        if not usage.calls:
            previous = _load_index_costs().get("graph", {})

            stats.update({
                key: previous[key]
                for key in (
                    "calls",
                    "input_tokens",
                    "output_tokens",
                    "llm_seconds",
                    "cost_usd",
                )
                if key in previous
            })

        _save_index_cost("graph", stats)

    if limit:
        print(
            f"  WARNING: out/graph.json now holds only {len(pages)} pages "
            "(smoke test, cost not recorded). "
            "Run `python -m kb.graph_build` without --limit "
            "before graph_rag or the benchmark."
        )

    return g, stats


def _load_index_costs() -> dict:
    path = config.OUT / "index_costs.json"

    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))

    return {}


# node-link JSON uses "from"/"to" for endpoints so that the edge
# attribute "source" can preserve the original page slug.
_ENDPOINTS = {
    "source": "from",
    "target": "to",
}


def save(g: nx.MultiDiGraph) -> None:
    """Save graph as JSON and GraphML."""
    config.OUT.mkdir(parents=True, exist_ok=True)

    data = nx.node_link_data(
        g,
        edges="edges",
        **_ENDPOINTS,
    )

    (config.OUT / "graph.json").write_text(
        json.dumps(data, ensure_ascii=False),
        encoding="utf-8",
    )

    flat = nx.MultiDiGraph()

    for node, attrs in g.nodes(data=True):
        flat.add_node(
            node,
            **{
                key: str(value)
                for key, value in attrs.items()
            },
        )

    for source, target, attrs in g.edges(data=True):
        flat.add_edge(
            source,
            target,
            **{
                key: str(value)
                for key, value in attrs.items()
            },
        )

    nx.write_graphml(
        flat,
        config.OUT / "graph.graphml",
    )


def load() -> nx.MultiDiGraph:
    """Load graph from out/graph.json."""
    path = config.OUT / "graph.json"

    if not path.exists():
        raise SystemExit(
            "out/graph.json missing: run "
            "`python -m kb.graph_build` first"
        )

    data = json.loads(path.read_text(encoding="utf-8"))

    if data["edges"] and "from" not in data["edges"][0]:
        raise SystemExit(
            "out/graph.json uses the old format, which lost each edge's "
            "source page: rerun `python -m kb.graph_build` "
            "(extracted triples are cached, so no new LLM calls)"
        )

    return nx.node_link_graph(
        data,
        directed=True,
        multigraph=True,
        edges="edges",
        **_ENDPOINTS,
    )


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="deterministic + derived layers only",
    )

    parser.add_argument(
        "--limit",
        type=int,
        help="limit number of pages for a smoke test",
    )

    parser.add_argument(
        "--similar",
        action="store_true",
        help="add SIMILAR_TO edges",
    )

    args = parser.parse_args()

    _, stats = build(
        use_llm=not args.no_llm,
        limit=args.limit,
        similar=args.similar,
    )

    print(json.dumps(stats, indent=2, ensure_ascii=False))
