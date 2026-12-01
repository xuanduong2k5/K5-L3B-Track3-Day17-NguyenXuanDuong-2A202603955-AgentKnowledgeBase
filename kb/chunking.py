"""Part 2a — Chunking.

Two strategies so you can *measure* the difference in the benchmark:

  fixed    - sliding window of N characters (the naive baseline, provided)
  heading  - one chunk per markdown section, prefixed with a breadcrumb
             "Page title > H2 > H3" so a chunk still makes sense out of context (you write it)

Every chunk is a dict:
    {"id": "graph-nexus-features-pdf-export#3", "slug": ..., "title": ..., "section": ...,
     "breadcrumb": "PDF Export > Dependencies", "text": "PDF Export > Dependencies\n\nNone. ..."}
"""

from __future__ import annotations

import re

from .crawl import load_pages

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE = re.compile(r"^```")


def fixed_chunks(page: dict, size: int = 1200, overlap: int = 200) -> list[dict]:
    """Naive baseline: cut the page body every `size` characters with `overlap`."""
    body = page["markdown"]
    out, start, i = [], 0, 0

    while start < len(body):
        text = body[start:start + size]
        out.append(_chunk(page, i, page["title"], text))
        i += 1
        start += size - overlap

    return out


def heading_chunks(page: dict, max_chars: int = 2000) -> list[dict]:
    """One chunk per section, text prefixed with its breadcrumb."""
    lines = page["markdown"].splitlines()

    chunks = []
    heading_path = []
    current_body = []
    in_fence = False
    chunk_index = 0

    def flush():
        nonlocal chunk_index

        body = "\n".join(current_body).strip()

        # Skip empty sections
        if not body:
            return

        breadcrumb = " > ".join(
            [page["title"]] + heading_path
        )

        # Split long sections by blank lines
        paragraphs = re.split(r"\n\s*\n", body)
        pieces = []
        current_piece = ""

        for paragraph in paragraphs:
            paragraph = paragraph.strip()

            if not paragraph:
                continue

            # A single paragraph may exceed max_chars
            if len(paragraph) > max_chars:
                if current_piece:
                    pieces.append(current_piece)
                    current_piece = ""

                for start in range(0, len(paragraph), max_chars):
                    pieces.append(paragraph[start:start + max_chars])

                continue

            candidate = (
                current_piece + "\n\n" + paragraph
                if current_piece
                else paragraph
            )

            if len(candidate) <= max_chars:
                current_piece = candidate
            else:
                if current_piece:
                    pieces.append(current_piece)

                current_piece = paragraph

        if current_piece:
            pieces.append(current_piece)

        # Create chunks with breadcrumb
        for piece in pieces:
            text = breadcrumb + "\n\n" + piece
            chunks.append(
                _chunk(page, chunk_index, breadcrumb, text)
            )
            chunk_index += 1

    for line in lines:
        # Detect code fences
        if _FENCE.match(line.strip()):
            in_fence = not in_fence
            current_body.append(line)
            continue

        # Headings inside code fences are ignored
        if not in_fence:
            match = _HEADING.match(line)

            if match:
                level = len(match.group(1))
                heading_text = match.group(2).strip()

                # Flush previous section
                flush()
                current_body = []

                # H1 is the page title, do not repeat it
                if level == 1:
                    heading_path = []
                    continue

                # Remove headings at the same or deeper level
                heading_path = heading_path[:level - 2]

                heading_path.append(heading_text)
                continue

        current_body.append(line)

    # Flush the last section
    flush()

    return chunks


def _chunk(page: dict, i: int, breadcrumb: str, text: str) -> dict:
    return {
        "id": f"{page['slug']}#{i}",
        "slug": page["slug"],
        "title": page["title"],
        "section": page.get("section", ""),
        "breadcrumb": breadcrumb,
        "text": text
    }


def build_chunks(
    strategy: str = "heading",
    pages: list[dict] | None = None
) -> list[dict]:

    pages = pages if pages is not None else load_pages()

    fn = heading_chunks if strategy == "heading" else fixed_chunks

    return [
        chunk
        for page in pages
        for chunk in fn(page)
    ]


if __name__ == "__main__":
    for strategy in ("fixed", "heading"):
        chunks = build_chunks(strategy)
        sizes = sorted(len(c["text"]) for c in chunks)

        print(
            f"{strategy:8s} {len(chunks):5d} chunks, "
            f"median {sizes[len(sizes) // 2]} chars, "
            f"max {sizes[-1]}"
        )

    sample = [
        c for c in build_chunks("heading")
        if c["slug"].endswith("pdf-export")
    ][:3]

    for c in sample:
        print(
            "\n---", c["id"], "|", c["breadcrumb"],
            "\n", c["text"][:300]
        )
