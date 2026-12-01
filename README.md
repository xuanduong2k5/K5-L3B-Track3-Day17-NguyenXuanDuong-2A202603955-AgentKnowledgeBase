<p align="center">
  <img src="docs/assets/hero.svg" alt="Agent Knowledge Base · Day 17 · Track 3" width="100%">
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/python-3.11%2B-5a46a8?style=flat-square">
  <img alt="Lab" src="https://img.shields.io/badge/lab-~5%20gi%E1%BB%9D-1b1f4b?style=flat-square">
  <img alt="Corpus" src="https://img.shields.io/badge/corpus-Graph%20Nexus%20110%20trang-2f8f5b?style=flat-square">
  <img alt="Benchmark" src="https://img.shields.io/badge/benchmark-6%20h%E1%BB%87%20th%E1%BB%91ng%20%C3%97%2025%20c%C3%A2u-f2a541?style=flat-square">
  <img alt="Track" src="https://img.shields.io/badge/AI20K-K5%20%C2%B7%20Day%2017%20%C2%B7%20Track%203-667085?style=flat-square">
</p>

<h3 align="center">Cho cùng một LLM sáu cách tìm tri thức: flat RAG, agentic, wiki, knowledge graph.<br>Rồi đo xem cách nào <em>đáng tiền index</em>, bằng số liệu của chính bạn.</h3>

---

**Day 17 · Track 3 · Bài nộp cá nhân.** Xem [hướng dẫn nộp bài](SUBMISSION.md), [rubric](Rubric.md) và [mẫu báo cáo](REPORT_TEMPLATE.md).

> Corpus: tài liệu SDK **Graph Nexus** (thư viện JavaScript vẽ đồ thị, hư cấu) —
> <https://dark-kazansky.github.io/graph-nexus-docs/site/index.html> · 110 trang · đã crawl sẵn vào `data/raw/`.

## Mục tiêu

Một agent chỉ trả lời tốt được khi nó **tìm đúng và đủ** ngữ cảnh. Lab này dựng 6 cách đưa tri thức cho cùng một LLM, rồi đo chúng trên **cùng 25 câu hỏi**:

| Hệ thống | Ý tưởng | Module |
|---|---|---|
| `closed_book` | Không retrieval: mốc dưới | `kb/flat_rag.py` |
| `flat` | Top-k chunk BM25 (+embedding, RRF) → trả lời một lần | `kb/flat_rag.py` |
| `agentic` | Vòng lặp *search → judge "đủ ngữ cảnh chưa?" → open / follow link* | `kb/agentic_rag.py` |
| `wiki` | Biên dịch trước tài liệu thành 22 trang chủ đề (Karpathy "LLM wiki"), phát hiện mâu thuẫn | `kb/compile_wiki.py` |
| `graph` | Knowledge graph 3 lớp → GraphRAG (seed → mở rộng k-hop → văn bản hoá) | `kb/graph_build.py`, `kb/graph_rag.py` |
| `hybrid` | GraphRAG + chunk BM25 | `kb/graph_rag.py --hybrid` |

```mermaid
flowchart LR
    RAW[("📚 data/raw/*.md<br/>110 trang tài liệu")]

    subgraph CHUNK["🔎 Nhánh 1 · Chunk retrieval"]
        direction LR
        C1["✂️ chunking"] --> C2["BM25 + embedding<br/>gộp bằng RRF"]
    end

    subgraph WIKI["📖 Nhánh 2 · Compiled wiki"]
        direction LR
        W1["📝 page notes<br/><i>model fast</i>"] --> W2["🧩 topic compile<br/><i>model strong</i>"] --> W3["22 trang chủ đề<br/>+ phát hiện mâu thuẫn"]
    end

    subgraph KG["🕸️ Nhánh 3 · Knowledge graph 3 lớp"]
        direction LR
        G1["deterministic<br/>section · link · API"] --> G3["derived<br/>MENTIONED_IN · RELATED"]
        G2["LLM triples<br/>có evidence"] --> G3
        G3 --> G4[("graph.json")]
        G5["✨ SIMILAR_TO<br/><i>stretch</i>"] -.-> G4
    end

    RAW --> CHUNK & WIKI & KG

    CB(["⚪ closed_book<br/>không retrieval"])
    FLAT(["🔵 flat<br/>top-k → trả lời 1 lần"])
    AG(["🟣 agentic<br/>search → judge → open / follow"])
    WK(["🟢 wiki<br/>đọc trang chủ đề"])
    GR(["🟠 graph<br/>seed → k-hop → văn bản hoá"])
    HY(["🔴 hybrid<br/>graph + chunk"])

    CHUNK --> FLAT & AG
    WIKI --> WK
    KG --> GR
    CHUNK & KG --> HY

    Q[/"❓ 25 câu hỏi"/] --> BENCH
    BENCH{{"📊 benchmark.py<br/>judge · recall · latency · cost"}}
    CB & FLAT & AG & WK & GR & HY --> BENCH
    BENCH --> OUT[["📄 out/benchmark.md<br/>→ REPORT.md của bạn"]]

    classDef src fill:#fef3c7,stroke:#d97706,color:#000
    classDef sys fill:#e0e7ff,stroke:#4f46e5,color:#000
    classDef eval fill:#dcfce7,stroke:#16a34a,color:#000
    classDef stretch fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray:4 3,color:#374151
    class RAW,Q src
    class CB,FLAT,AG,WK,GR,HY sys
    class BENCH,OUT eval
    class G5 stretch
```

> Không thấy sơ đồ? GitHub, VS Code (extension Markdown Preview Mermaid) và Obsidian đều vẽ được khối `mermaid`.

Sau lab, bạn trả lời được bằng số liệu của chính mình: **khi nào graph/wiki đáng tiền index, khi nào flat RAG là đủ.**

---

## 0. Setup (15 phút)

macOS / Linux:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # chọn MỘT provider, điền key của bạn
python check_setup.py       # kiểm Python, thư viện, corpus, provider
pytest -q                   # chạy offline với LLM giả; ở bản starter các test của phần chưa làm sẽ fail
```

Windows PowerShell:

```powershell
py -3 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python check_setup.py
pytest -q
```

Provider (`LLM_PROVIDER` trong `.env`):

| Giá trị | Cần gì |
|---|---|
| `anthropic` (mặc định) | `ANTHROPIC_API_KEY` |
| `bedrock` | `AWS_BEARER_TOKEN_BEDROCK` hoặc AWS credentials, `pip install boto3` |
| `openai` | `OPENAI_API_KEY`, tuỳ chọn `OPENAI_BASE_URL` (vLLM, Ollama, OpenRouter… đều được) |
| `stub` | Không gọi mạng; chỉ dùng cho test |

Hai tầng model: `MODEL_STRONG` (trả lời, trích triple, biên dịch wiki, chấm điểm) và `MODEL_FAST` (judge retrieval, ghi chú trang). **Mọi lệnh gọi LLM được cache** trong `out/cache/llm_cache.jsonl`: chạy lại miễn phí, cache hit vẫn báo latency gốc. `WORKERS` điều khiển số lời gọi song song.

### 0.1 Đọc repo trước (trả lời trong báo cáo)

1. `kb/llm.py`: vì sao benchmark công bằng giữa các hệ thống? Token của các thread song song được cộng vào đâu?
2. `kb/crawl.py`: một trang trong `data/raw/` có những trường metadata nào? `prev/next`, `links`, `symbols` sẽ được dùng ở phần nào?
3. `data/questions.json`: có những loại câu hỏi nào? Loại nào bạn đoán flat RAG sẽ thua?

---

## Part 1 — Khám phá corpus (15 phút)

Corpus đã crawl sẵn. Nếu muốn crawl lại: `python -m kb.crawl` (~1 phút, có delay lịch sự).

**Việc cần làm:** viết vài dòng Python/shell (không nộp code) để trả lời:

- Bao nhiêu trang mỗi section? Trang dài nhất/ngắn nhất?
- Có bao nhiêu trang gần như trùng nhau? (gợi ý: `timeline-react` vs `timeline-js`)
- Những symbol API nào xuất hiện ở nhiều trang nhất?

**Checkpoint 1:** bảng thống kê + 1 đoạn nhận xét: corpus này có đặc điểm gì làm *chunk-level* retrieval khó (trùng lặp, thông tin rải nhiều trang, mâu thuẫn)?

---

## Part 2 — Chunking, BM25, RRF, Flat RAG (40 phút)

Files: `kb/chunking.py`, `kb/retriever.py` (`flat_rag.py` cho sẵn).

| TODO | Hàm |
|---|---|
| 2a | `heading_chunks(page)`: cắt theo heading, mỗi chunk mang breadcrumb `Title > H2 > H3`, không cắt giữa code fence, chia nhỏ section quá `max_chars` |
| 2b | `BM25.scores(query)`: công thức Okapi BM25 (k1=1.5, b=0.75) |
| 2c | `rrf(rankings, k=60)`: Reciprocal Rank Fusion |

`tokenize()` cho sẵn: tách `camelCase` và `dotted.names` (`setMapMode` → `set map mode setmapmode`) — đọc để hiểu vì sao điều này quan trọng với tài liệu API.

```bash
python -m kb.flat_rag "How do I check WebGL support?"
pytest -q -k "chunk or bm25 or rrf or retrieval"
```

**Checkpoint 2:**
- So sánh `fixed_chunks` vs `heading_chunks` trên ≥ 5 câu hỏi (sửa `strategy=` trong `flat_rag.answer`). Chiến lược nào đưa đúng trang vào top-6 nhiều hơn? Vì sao breadcrumb giúp BM25?
- Tuỳ chọn: bật `EMBED_MODEL` và so BM25 với BM25+embedding (RRF).

---

## Part 3 — Agentic retrieval với *sufficient context* (40 phút)

File: `kb/agentic_rag.py`. Ý tưởng từ *Sufficient Context* (Joren et al., ICLR 2025): trước khi trả lời, hỏi một model nhanh *"bằng chứng hiện có đã đủ chưa?"*.

| TODO | Hàm |
|---|---|
| 3a | `judge(question, evidence, history)` → JSON `{"sufficient": bool, "missing": str, "action": "search\|open_page\|follow_links\|answer", "arg": str}`; parse lỗi thì fallback an toàn |
| 3b | `answer(question, max_steps=4)`: vòng lặp *search ban đầu → judge → gọi tool → gộp evidence (giới hạn `MAX_EVIDENCE_CHARS`) → lặp*; dừng khi judge chọn `answer`, hết bước, hoặc bị kẹt (hành động không thêm bằng chứng mới); nếu vẫn thiếu thì generator được phép nói *"The documentation does not cover this"* |

Ba tool cho sẵn: `search`, `open_page` (cả trang, cắt ở `PAGE_CHARS`), `follow_links` (trang được liên kết từ trang hiện tại).

```bash
python -m kb.agentic_rag "Can I use the 3D view together with map mode?"
```

Mỗi lần chạy CLI sẽ append một record JSONL (câu hỏi, câu trả lời, trang nguồn và trace từng bước) vào `out/agentic_trace.jsonl`. Đổi vị trí file bằng `--trace-out PATH`.

**Checkpoint 3:** in trace (`steps`) cho 3 câu: một câu dừng ngay bước 1, một câu phải `follow_links`, một câu unanswerable (q24/q25). Agentic tốn thêm bao nhiêu lời gọi LLM so với flat? Ghi chú: Pi-Serini (Hsu, Yang & Lin 2026) cho thấy BM25 được tinh chỉnh tốt, đủ độ sâu truy hồi, cộng một agent có tool `search`/`browse`/`read` đã đủ mạnh cho deep research, nên đừng vội kết luận cần embedding trước khi thử tăng `k` hoặc chỉnh BM25.

---

## Part 4 — Compiled wiki + phát hiện mâu thuẫn (45 phút)

File: `kb/compile_wiki.py`. Thay vì retrieve chunk lúc hỏi, ta **biên dịch trước**: mỗi trang → ghi chú (fast model) → gom theo 22 chủ đề đóng (`TOPICS`) → mỗi chủ đề một trang wiki (strong model) trong `data/wiki/`.

| TODO | Hàm |
|---|---|
| 4a | `page_notes(page)`: prompt `NOTES_SYSTEM`, parse JSON `{topics, facts}`, **chỉ giữ topic có trong `TOPICS`** |
| 4b | `find_near_duplicates(pages)`: Jaccard trên shingle 5 từ, ngưỡng 0.5, chỉ so trang **khác section**; trả về `{bản_sao: bản_gốc}` |
| 4c | `compile_topic(...)`: định dạng facts theo nguồn `[slug]`, gọi strong model với `COMPILE_SYSTEM`; mâu thuẫn giữa các nguồn phải thành dòng `CONFLICT:` |

```bash
python -m kb.compile_wiki --limit 10     # smoke test rẻ
python -m kb.compile_wiki                # ~110 fast + ~22 strong calls (cache)
python -m kb.compile_wiki --ask "Does PDF export need a third-party library?"
grep -l CONFLICT data/wiki/*.md
```

**Checkpoint 4:** wiki của bạn có tìm ra mâu thuẫn nào không? Trích dòng `CONFLICT:` và kiểm tra lại trên trang gốc. Chi phí index (xem `out/index_costs.json`) là bao nhiêu?

---

## Part 5 — Knowledge graph 3 lớp (45 phút)

File: `kb/graph_build.py`. Ontology đóng: 8 loại thực thể (`ENTITY_TYPES`), 8 quan hệ (`RELATIONS`).

| Lớp | TODO | Nội dung |
|---|---|---|
| (a) deterministic | `deterministic_layer(g, pages)` | Node `page:/section:/sym:/obj:`; cạnh `IN_SECTION`, `NEXT`, `LINKS_TO`, `MENTIONS`, `MEMBER_OF` từ metadata, **không cần LLM** |
| (b) LLM | `extract_triples(page)` | Prompt → mảng JSON triple; **loại** triple sai ontology hoặc có `evidence` không xuất hiện trong trang (`evidence_ok`) |
| (c) derived | `derived_layer(g, min_shared=2)` | `MENTIONED_IN` từ triple LLM; `RELATED` (có `weight`) giữa hai trang chia sẻ ≥ 2 thực thể |

```bash
python -m kb.graph_build --no-llm          # lớp (a)+(c), tức thì: ~399 node / ~1400 cạnh
python -m kb.graph_build --limit 10        # thử lớp LLM trên 10 trang
python -m kb.graph_build                   # đầy đủ (~110 strong calls, cache, chạy tiếp được nếu bị ngắt)
python -m kb.viz --entity "map mode"       # out/graph.html — bấm cạnh để xem evidence
```

**Checkpoint 5:** thống kê node/cạnh theo loại và theo lớp; tỉ lệ triple bị loại vì sai ontology / sai evidence; 3 triple bạn thấy hữu ích nhất và 1 triple sai lọt qua bộ lọc.

---

## Part 6 — GraphRAG (30 phút)

File: `kb/graph_rag.py`.

| TODO | Hàm |
|---|---|
| 6a | `seeds(question, g)`: khớp nhãn thực thể trong câu hỏi (dài trước) + top trang BM25 |
| 6b | `expand(g, start, hops=2)`: BFS theo **cả cạnh vào và ra**, bỏ `SKIP_RELATIONS` (cấu trúc), **không mở rộng qua hub** có bậc > `HUB_DEGREE` (seed vẫn được mở rộng) |
| 6c | `textualize(g, question, nodes, edges)`: xếp hạng fact, tối đa `MAX_FACTS`, mỗi fact ghi nguồn; gắn 1 đoạn văn cho mỗi trang trong top `MAX_PAGES` |

```bash
python -m kb.graph_rag "Can I use the 3D view together with map mode?"
python -m kb.graph_rag --hybrid "Does PDF export require any third-party library?"
python -m kb.graph_rag --related "map mode"
```

**Checkpoint 6:** với q11 (mâu thuẫn PDF), những trang nào lọt vào subgraph? So sánh với top-6 của flat. Điều gì xảy ra nếu bỏ hub cut-off?

---

## Part 7 — Benchmark (30 phút + thời gian chạy)

File: `kb/benchmark.py`.

| TODO | Hàm |
|---|---|
| 7a | `page_recall(pages, gold)`: tỉ lệ trang gold có trong ngữ cảnh; `None` nếu không có gold (câu unanswerable) |
| 7b | `judge(q, answer)`: LLM-as-judge chấm 0 / 0.5 / 1 với `JUDGE_SYSTEM`; câu unanswerable mà trả lời chứa câu từ chối → 1 không cần gọi LLM; kẹp giá trị lạ về mức gần nhất |

```bash
python -m kb.benchmark --systems flat,agentic --ids q01,q11     # thử nhỏ
python -m kb.benchmark                                          # 6 hệ thống × 25 câu, chạy tiếp được
python -m kb.benchmark --report                                 # out/benchmark.md
```

Báo cáo gồm: accuracy, gold-page recall, latency, số lời gọi LLM, token, chi phí/câu; accuracy theo loại câu; chi phí index một lần (wiki, graph); điểm từng câu.

**Checkpoint 7:** dán `out/benchmark.md` vào báo cáo và trả lời:
1. Hệ thống nào thắng ở từng loại câu? Vì sao (dẫn chứng bằng 1–2 câu cụ thể)?
2. Gold-page recall có giải thích được accuracy không? Có trường hợp recall cao mà vẫn sai không?
3. Tính điểm hoà vốn: sau bao nhiêu câu hỏi thì chi phí index của wiki/graph được bù bằng tiết kiệm token lúc hỏi (hoặc không bao giờ)?
4. Judge cùng model với generator: thiên lệch nào có thể xảy ra (tự ưu tiên câu trả lời của chính mình, ưu tiên câu dài; xem Zheng et al. 2023, Panickssery et al. 2024)? Kiểm tra tay 5 câu và báo tỉ lệ đồng ý với judge.
5. Với 25 câu, chênh lệch bao nhiêu điểm % là có ý nghĩa? Tính khoảng tin cậy 95% bằng bootstrap: lấy mẫu lại 25 câu có hoàn lại 1000 lần từ bảng điểm từng câu, tính hiệu accuracy giữa hai hệ thống ở mỗi lần, lấy phân vị 2,5% và 97,5%. Khoảng chứa 0 nghĩa là chưa đủ bằng chứng hệ thống nào hơn.

---

## Nộp bài và chấm điểm

- Cách nộp, tên repo, danh sách tệp: [SUBMISSION.md](SUBMISSION.md).
- Thang điểm 100 (+10 bonus), điều kiện được chấm, trừ điểm: [Rubric.md](Rubric.md).
- Báo cáo: sao chép [REPORT_TEMPLATE.md](REPORT_TEMPLATE.md) thành `REPORT.md`.
- Dùng trợ lý AI khi làm lab: đọc [AGENTS.md](AGENTS.md).

## Stretch goals

- **Bộ chuyển hướng (router):** phân loại câu hỏi rồi chọn flat / agentic / graph; so sánh accuracy–cost với từng hệ thống đơn lẻ.
- **Cập nhật tăng dần:** sửa một trang trong `data/raw/`, chỉ biên dịch lại các chủ đề và triple bị ảnh hưởng; đo chi phí so với build lại toàn bộ.
- **Entity resolution:** gộp `map mode` / `Map Mode` / `setMapMode` bằng embedding; đo ảnh hưởng tới GraphRAG.
- **Judge độc lập:** chấm lại bằng model khác họ, tính Cohen's κ giữa hai judge.
- **So với thước đo có sẵn:** chấm lại một hệ thống bằng các chỉ số của RAGAS (faithfulness, context recall) và so với judge 0/0,5/1 của lab: hai cách có xếp hạng giống nhau không?
- **Global summaries (bonus +5 trong Rubric):** GraphRAG gốc mạnh ở câu hỏi bao quát toàn corpus nhờ tóm tắt cộng đồng (community summaries; xem chế độ Global search trong tài liệu Microsoft GraphRAG). Gom cộng đồng bằng `networkx.community.louvain_communities`, tóm tắt mỗi cộng đồng, rồi đo trên các câu `aggregation` có sẵn (không sửa `questions.json`).
- **Cạnh `SIMILAR_TO` (nâng cao, gợi ý từ dạng "sản phẩm tương tự giữa các ngân hàng"):** hoàn thiện `similar_layer()` trong `kb/graph_build.py` — nối hai Symbol/Entity **cùng loại** khi tập trang chứa chúng có Jaccard ≥ 0,5 (mỗi bên xuất hiện ≥ 3 trang), rồi `python -m kb.graph_build --similar`. Có thể dùng sẵn `networkx.jaccard_coefficient` hoặc `networkx.adamic_adar_index` trên đồ thị hai phía thực thể–trang. Lấy mẫu 20 cạnh và tự gán đúng/sai để ước lượng precision; thay đồng xuất hiện bằng cosine embedding của mô tả (`EMBED_MODEL`) và so sánh; chạy lại `graph`/`hybrid` trên nhóm `multi_hop + cross_component` để xem cạnh mới giúp hay gây nhiễu (nhớ thêm `SIMILAR_TO` vào bộ lọc facts trong `graph_rag.py` nếu muốn dùng nó làm bằng chứng). Không có test chấm tự động cho phần này.
- **Contextual BM25:** trước khi lập chỉ mục, nhờ fast model viết 1–2 câu ngữ cảnh (50–100 token) đặt trước mỗi chunk (kỹ thuật *Contextual Retrieval* của Anthropic; họ báo giảm 49% lỗi top-20 khi kết hợp với embedding, số đo nội bộ, các đánh giá độc lập cho mức tăng nhỏ hơn). So gold-page recall của `heading_chunks` có và không có ngữ cảnh; breadcrumb sẵn có đã là một dạng ngữ cảnh rẻ, vậy LLM thêm được gì?
- **Baseline nhồi cả corpus:** corpus khoảng 490 KB (cỡ 120K token), dưới ngưỡng 200K token mà Anthropic gợi ý có thể đưa thẳng toàn bộ vào prompt (kèm prompt caching) thay vì RAG. Chạy thử trên 5 câu bằng model có cửa sổ đủ lớn và so accuracy, chi phí, độ trễ với flat. Khi nào RAG vẫn đáng làm?
- **GraphRAG "lười":** LazyGraphRAG (Microsoft) bỏ bước LLM lúc lập chỉ mục, chỉ dùng cụm danh từ + đồng xuất hiện (giống lớp (a)+(c) của lab) và dời lời gọi LLM sang lúc hỏi. Chạy `graph`/`hybrid` trên đồ thị `--no-llm` và so với đồ thị đầy đủ: lớp LLM đáng bao nhiêu điểm so với ~110 lời gọi strong?
- **Vietnamese queries:** dùng `question_vi` trong `questions.json` — BM25 tiếng Anh xử lý ra sao? Thử query rewriting.


## Tài liệu tham khảo

- Joren et al., *Sufficient Context: A New Lens on Retrieval Augmented Generation Systems*, ICLR 2025 — arXiv:2411.06037
- Edge et al., *From Local to Global: A Graph RAG Approach to Query-Focused Summarization* — arXiv:2404.16130; tài liệu Microsoft GraphRAG (Local / Global / DRIFT search) — microsoft.github.io/graphrag
- Guo et al., *LightRAG: Simple and Fast Retrieval-Augmented Generation* — arXiv:2410.05779
- Gutiérrez et al., *From RAG to Memory: Non-Parametric Continual Learning for Large Language Models* (HippoRAG 2) — arXiv:2502.14802
- Han et al., *RAG vs. GraphRAG: A Systematic Evaluation and Key Insights* — arXiv:2502.11371
- Xiang et al., *When to use Graphs in RAG: A Comprehensive Analysis for Graph Retrieval-Augmented Generation* (GraphRAG-Bench) — arXiv:2506.05690
- Hsu, Yang & Lin, *Rethinking Agentic Search with Pi-Serini: Is Lexical Retrieval Sufficient?* — arXiv:2605.10848
- Anthropic, *Introducing Contextual Retrieval* (2024) — anthropic.com/research/contextual-retrieval
- Edge, Trinh & Larson, *LazyGraphRAG: Setting a new standard for quality and cost* (Microsoft Research blog, 11/2024)
- Singh et al., *Agentic Retrieval-Augmented Generation: A Survey on Agentic RAG* — arXiv:2501.09136
- A. Karpathy, *LLM Wiki* (gist) — gist.github.com/karpathy/442a6bf555914893e9891c11519de94f
- Zheng et al., *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena* — arXiv:2306.05685
- Panickssery et al., *LLM Evaluators Recognize and Favor Their Own Generations* — arXiv:2404.13076
- Es et al., *RAGAS: Automated Evaluation of Retrieval Augmented Generation* — arXiv:2309.15217
- Robertson & Zaragoza, *The Probabilistic Relevance Framework: BM25 and Beyond* (2009)
- Cormack et al., *Reciprocal Rank Fusion outperforms Condorcet and individual Rank Learning Methods*, SIGIR 2009
- Slide *Phase 2 – Day 17* của khoá học
