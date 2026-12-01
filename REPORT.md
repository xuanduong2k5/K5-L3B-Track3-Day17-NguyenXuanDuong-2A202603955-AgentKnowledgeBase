# Báo cáo Lab Day 17 — Agent Knowledge Base

**Họ tên:** Nguyễn Xuân Dương · **MSSV:** 2A2020603955  
**Provider / model:** `LLM_PROVIDER=openai` · `MODEL_STRONG=gpt-4o` · `MODEL_FAST=gpt-4o-mini`

> Báo cáo được đối chiếu với mã nguồn và các artifact đang có trên nhánh `main` của repository. Những kết quả runtime không được commit được nêu rõ là chưa thể xác minh; không suy diễn trace, triple hoặc đánh giá thủ công từ mã nguồn.

## 0. Đọc repo (mục 0.1)

1. **Vì sao benchmark công bằng? Token của các thread song song được cộng vào đâu?**  
   Các hệ thống chạy trên cùng 25 câu hỏi và cùng quy trình đo. Trong `run_one()`, usage được reset trước khi gọi hệ thống, ghi nhận sau khi hệ thống trả lời, sau đó judge mới được gọi; usage của judge bị loại khỏi kết quả. Cách này tách chi phí trả lời khỏi chi phí chấm. Với `llm.imap()`, mỗi worker reset counter usage riêng; sau khi xử lý, usage được `_merge` vào counter của thread gọi dưới lock. Cơ chế này giúp tổng usage bao gồm cả các lời gọi chạy song song, tránh mất số liệu do các worker cập nhật counter đồng thời.

2. **Metadata của một trang trong `data/raw/`; `prev/next`, `links`, `symbols` dùng ở phần nào?**  
   Ví dụ metadata của `graph-nexus-about-alpha-beta-features`:
   ```json
   {
     "url": "https://dark-kazansky.github.io/graph-nexus-docs/graph-nexus/about/alpha-beta-features.html",
     "title": "Alpha/Beta Features",
     "section": "about",
     "prev": "graph-nexus-about-accessibility",
     "next": "graph-nexus-about-deprecation-process",
     "links": ["graph-nexus-api"],
     "symbols": []
   }
   ```
   `prev`/`next` chỉ trang trước/sau trong điều hướng tài liệu; `links` là các liên kết từ trang, được dùng bởi `follow_links` và cạnh `LINKS_TO`; `symbols` liệt kê API symbol để tạo node Symbol và cạnh `MENTIONS` trong graph.

3. **Các loại câu hỏi và dự đoán flat RAG sẽ thua:**  
   Có sáu loại: `aggregation`, `conflict`, `cross_component`, `multi_hop`, `single_hop`, `unanswerable`. Dự đoán flat RAG có thể yếu ở `conflict` và câu hỏi cần ghép nhiều trang (`cross_component`, `multi_hop`). Kết quả thực tế: flat đạt 100% ở `cross_component` (3 câu) và `multi_hop` (4 câu), nhưng 50% ở `conflict` (1 câu). Vì vậy dự đoán chỉ đúng một phần; số mẫu từng nhóm còn nhỏ.

## 1. Khám phá corpus

| Section | Số trang |
|---|---:|
| about | 5 |
| basics | 8 |
| best-practices | 7 |
| examples | 13 |
| features | 12 |
| graph-nexus | 3 |
| installing | 10 |
| integrations | 6 |
| site | 1 |
| timeline-js | 24 |
| timeline-react | 21 |
| **Tổng** | **110** |

- Trang ngắn nhất: `examples-teammessages` (**105 ký tự**).
- Trang dài nhất: `graph-nexus-timeline-js-api` (**41.246 ký tự**).
- Số trang trùng gần đúng được ánh xạ: **16 trang** (được ánh xạ về trang canonical theo thống kê indexing wiki).
- Symbol phổ biến nhất: `Chart.load` (**12 trang**).

Corpus tập trung nhiều trang ở `timeline-js` (24) và `timeline-react` (21), trong khi một số section chỉ có 1–3 trang. Chênh lệch độ dài rất lớn, từ 105 đến 41.246 ký tự, khiến chunking phải xử lý cả trang rất ngắn lẫn tài liệu API dài. Chunk-level retrieval cũng có thể gặp khó khi câu hỏi cần ghép thông tin ở nhiều phần hoặc nhiều trang, vì mỗi chunk chỉ chứa một đoạn cục bộ.

## 2. Chunking, BM25, flat RAG

| Câu hỏi | Gold page | `fixed` top-6 có gold? | `heading` top-6 có gold? |
|---|---|---|---|
| q01 | `graph-nexus-integrations-webgl` | Có | Có |
| q02 | `graph-nexus-integrations-webgl` | Có | Có |
| q03 | `graph-nexus-basics-layout-basics` | Có | Có |
| q04 | `graph-nexus-basics-combos`; `graph-nexus-basics-layout-basics` | Có | Có |
| q05 | `graph-nexus-features-self-links` | Có | Có |

**Vì sao breadcrumb và tokenizer tách `camelCase` giúp BM25?**  
Breadcrumb bổ sung ngữ cảnh tiêu đề/đường dẫn cho chunk, giúp từ khóa được hiểu trong đúng chủ đề. Tách `camelCase` giúp truy vấn như `selfLinks` có thể khớp cả `self` và `links`, thay vì phụ thuộc vào một token ghép. BM25 nhờ đó có thêm tín hiệu lexical để xếp hạng đoạn liên quan.

## 3. Agentic loop

Đã có artifact `out/bench_results.jsonl` (150 bản ghi: 6 hệ thống × 25 câu hỏi). File benchmark lưu `answer`, `pages`, `score`, `reason`, `steps`, `calls`, token và latency theo từng câu, nhưng **không lưu trường `trace`**. Trace được bổ sung riêng sau đó, vì vậy các kết luận về action/tool call phải dựa trên trace bổ sung, không suy ra chỉ từ `steps`.

| Trường hợp | Kết quả runtime từ `bench_results.jsonl` | Kết luận |
|---|---|---|
| q01 — trường hợp 1 bước | `steps=1`, `calls=2`, score **1,0**, recall **1,0**; câu trả lời dùng đúng `GraphNexus.webGLSupport()`. | Có thể xác nhận đây là ca hoàn tất trong 1 bước; không có trace để xác nhận action cụ thể là `answer`. |
| q02 — ca nhiều bước | Benchmark ghi `steps=2`, `calls=2`, score judge **1,0**, recall **1,0**; nhưng trace bổ sung cho thấy agent thực tế **abstain** sau 2 action `search`. | Điểm 1,0 là điểm judge, không chứng minh agent đã trả lời đúng; đây là trường hợp judge chấm cao dù output là abstention. |
| q24 — câu không có đáp án | `steps=3`, `calls=3`, score **1,0**, recall không áp dụng; agent abstain và nêu thiếu giá license theo developer seat. | Hành vi abstain phù hợp với expected. |
| q25 — câu không có đáp án | `steps=3`, `calls=3`, score **1,0**, recall không áp dụng; agent abstain và nêu tài liệu không có hướng dẫn Svelte. | Hành vi abstain phù hợp với expected. |

Phân bố số bước agentic trong 25 câu: **13 câu 1 bước, 6 câu 2 bước, 5 câu 3 bước, 1 câu 4 bước**. q11 cũng chạy 1 bước/1 call nhưng chỉ đạt **0,5**: agent từ chối kết luận vì thiếu bằng chứng về dependency bổ sung, song không chỉ ra rõ hai trang tài liệu đang mâu thuẫn.

Agentic trung bình **2,2 LLM calls/câu**, so với flat **1,0**: tăng **1,2 calls/câu (120%)**. Input tokens trung bình **2.354** so với **1.005** của flat (**+134,2%**); output tokens **112** so với **64** (**+75%**). Agentic có **judge-scored accuracy 80%**, thấp hơn flat **92%**. Đây là điểm do judge model chấm, không phải tỷ lệ độ đúng đã được xác minh độc lập. Trace bổ sung cho thấy q02, q06 và q10 đều abstain trong khi judge vẫn chấm **1,0**; vì vậy không nên diễn giải các điểm này như bằng chứng rằng agent đã trả lời đúng. Kết quả cho thấy thêm vòng điều tra làm tăng chi phí suy luận nhưng không mặc nhiên cải thiện chất lượng.

### Trace thực tế bổ sung: 3D view và map mode

Đã có trace cho câu hỏi: **“Can I use the 3D view together with map mode?”** Kết quả:

- Agent chỉ thực hiện một action `search` với truy vấn `3D view map mode compatibility`.
- Tool trả `added=0`; agent không có evidence mới được đưa vào context.
- `sufficient=false`; agent abstain và nêu thiếu xác nhận về tương tác/tính tương thích.
- Danh sách `pages` trong output có `graph-nexus-features-3d-view` và `site`, nhưng trace không cho thấy một bước follow-up để đọc/khai thác bằng chứng cụ thể.

Đây là **retrieval miss / abstention không cần thiết**, không phải tài liệu thiếu thông tin: `triples.jsonl` đã có triple `(3D view, INCOMPATIBLE_WITH, Map mode)` với evidence nguyên văn: “Map mode is always 2D: `view3d` is ignored while a map is shown” (source `graph-nexus-features-3d-view`). Câu trả lời đáng ra phải nêu rõ: không thể dùng 3D view đồng thời với map mode; khi map được hiển thị, `view3d` bị bỏ qua và map mode luôn là 2D.

Trường hợp này cho thấy trace có giá trị hơn chỉ số `steps`: nó xác định được lỗi nằm ở truy xuất/đưa evidence vào context. Đây cũng là ví dụ thực tế cho thấy knowledge base có triple đúng nhưng agentic loop vẫn không tận dụng được.

**Cập nhật trace:** Trace điều hướng tùy chỉnh ở mục 10.2 đã xác nhận action `follow_links`; do đó không còn thiếu minh chứng cho action này. Trace 3D/map vẫn là ví dụ riêng về action `search` trả `added=0` và abstain.
## 4. Compiled wiki

- **Kết quả lint theo thống kê index:** `out/index_costs.json` ghi `conflict_lines = 10`. Tuy nhiên, file `data/wiki/_lint.md` và các trang wiki đã biên dịch không có trong repository (`.gitignore` loại `data/wiki/*.md`), nên không thể kiểm tra độc lập nội dung cả 10 dòng hay xác nhận có bao nhiêu dòng là conflict thực sự thay vì `None found.`. Báo cáo chỉ kết luận chắc chắn về conflict q11 sau khi đối chiếu trực tiếp tài liệu nguồn.
- **Đối chiếu conflict PDF export trên tài liệu nguồn:**
  - `graph-nexus-features-pdf-export.md`, mục Dependencies: “None. The PDF writer is built into Nexus, so there is nothing extra to install, import or load with a script tag.”
  - `graph-nexus-about-security.md`, phần ghi chú cuối mục Nexus Is Inherently Secure: “Using PDF chart export requires importing PDFKit and optionally SVG-to-PDFKit as third-party plugins.”
  - `graph-nexus-integrations-third-party-libraries.md`, mục Runtime dependencies: “PDF export uses PDFKit and can also use SVG-to-PDFKit.”

  Đây là mâu thuẫn trực tiếp về cách triển khai PDF export: trang PDF Export nói không cần cài/import thư viện ngoài, trong khi Security và Platforms and Dependencies nói PDF export dùng PDFKit (và có thể dùng SVG-to-PDFKit). Cần giữ cả hai phía trong câu trả lời thay vì tự chọn một bên. Phát biểu “core library không có dependency bắt buộc” ở trang Security/Platforms có thể cùng đúng với optional dependencies của tính năng; điểm không nhất quán nằm ở mô tả riêng cho PDF export.
- **Chi phí index wiki:** 132 LLM calls; **202.529 input / 34.291 output tokens**; 488,2 giây; **0,2703 USD**.
- Kết quả compile ghi nhận **110 pages**, **22 topics**, **16 duplicates**, **10 conflict lines**. Số lượng này lấy từ artifact thống kê; nội dung lint đầy đủ cần file `_lint.md` để audit.

Wiki đạt gold-page recall **94%**, nhưng accuracy chỉ **64%**. Lấy được trang chứa đáp án chưa đủ: hệ thống vẫn có thể tổng hợp sai, bỏ sót điều kiện hoặc xử lý mâu thuẫn chưa tốt. Nhóm `cross_component` chỉ đạt 33% dù recall tổng thể cao, cho thấy cần xem trace từng câu để xác định bằng chứng được dùng.

## 5. Knowledge graph

### Thống kê node và cạnh

Artifact `out/graph.json` được cung cấp và đã được đọc trực tiếp. Graph có **1.284 node** và **4.786 cạnh**.

| Loại node | Số lượng |
|---|---:|
| Symbol | 300 |
| Feature | 215 |
| Option | 192 |
| Value | 114 |
| Method | 113 |
| Page | 110 |
| Component | 68 |
| Object | 61 |
| Library | 57 |
| Event | 24 |
| Mode | 19 |
| Section | 11 |
| **Tổng** | **1.284** |

| Quan hệ | Số lượng | Lớp |
|---|---:|---|
| MENTIONED_IN | 1.371 | derived |
| RELATED | 1.040 | derived |
| MENTIONS | 494 | deterministic |
| PART_OF | 353 | llm |
| LINKS_TO | 347 | deterministic |
| CONFIGURED_BY | 321 | llm |
| MEMBER_OF | 277 | deterministic |
| REQUIRES | 172 | llm |
| IN_SECTION | 110 | deterministic |
| NEXT | 109 | deterministic |
| DEFAULT_IS | 81 | llm |
| INCOMPATIBLE_WITH | 40 | llm |
| ALTERNATIVE_TO | 33 | llm |
| IGNORES | 22 | llm |
| REPLACED_BY | 16 | llm |
| **Tổng cạnh** | **4.786** | |

### Kiểm tra triples

Artifact `out/triples.jsonl` có **1.038 triple đã được ghi ra sau bước lọc**, thuộc **104 source page**. Tất cả bản ghi có đủ các trường `head`, `head_type`, `relation`, `tail`, `tail_type`, `evidence`, `source`; có 8 relation và 8 entity type xuất hiện trong file.

| Relation | Số triple |
|---|---:|
| PART_OF | 353 |
| CONFIGURED_BY | 321 |
| REQUIRES | 172 |
| DEFAULT_IS | 81 |
| INCOMPATIBLE_WITH | 40 |
| ALTERNATIVE_TO | 33 |
| IGNORES | 22 |
| REPLACED_BY | 16 |
| **Tổng** | **1.038** |

Ba triple hữu ích, có evidence tương ứng:

1. `(Alpha features, DEFAULT_IS, not supported in production)` — evidence: “We do not support Alpha features in a production environment.” — source `graph-nexus-about-alpha-beta-features`.
2. `(3D view, INCOMPATIBLE_WITH, Map mode)` — evidence: “Map mode is always 2D: `view3d` is ignored while a map is shown” — source `graph-nexus-features-3d-view`.
3. `(Map mode, REQUIRES, Leaflet)` — evidence: “Map mode uses Leaflet, which ships inside the package” — source `site`.

**Triple sai lọt qua bộ lọc:** `(nested combos, INCOMPATIBLE_WITH, aggregateLinks)` — evidence: “Aggregate links work well with nested combos” — source `examples-aggregatedlinks`. Evidence có thật và không rỗng, nhưng nội dung nói hai tính năng *work well together*, trái nghĩa với quan hệ `INCOMPATIBLE_WITH`. Đây là false positive về ngữ nghĩa: kiểm tra evidence có liên quan/khớp văn bản không đủ để xác nhận chiều nghĩa của relation.

### Thống kê lọc candidate trước khi ghi triples

Log lọc bổ sung cung cấp thống kê trên **1.099 candidate đọc được**. Có **61 candidate bị loại (5,55%)**, còn **1.038 triple được chấp nhận**, khớp với số bản ghi trong `out/triples.jsonl`.

| Lý do | Số lượng | Tỉ lệ trên 1.099 candidate đọc được |
|---|---:|---:|
| Relation ngoài ontology | 56 | 5,10% |
| Evidence không đạt | 4 | 0,36% |
| Triple trùng | 1 | 0,09% |
| **Tổng bị loại** | **61** | **5,55%** |

Có **29 triple được nhận nhưng chuẩn hóa type về `Feature`**; đây là thao tác chuẩn hóa, **không tính là candidate bị loại**.

**Giới hạn dữ liệu:** một phản hồi cache chứa JSON không hợp lệ nên không xác định được số candidate bên trong. Vì vậy, mẫu số 1.099 chỉ là số candidate đọc được; các tỉ lệ trên chỉ mô tả tập candidate đọc được, **không khẳng định là toàn bộ candidate gốc**. Không suy rộng các tỉ lệ này thành tỷ lệ lỗi của toàn bộ quá trình extraction.

- **Chi phí indexing graph:** 110 LLM calls; **147.124 input / 74.525 output tokens**; 682,0 giây; **1,1131 USD**.
- **Tổng chi phí indexing Wiki + Graph:** **1,3834 USD** theo giá được ghi trong artifact chi phí.

Graph có 1.284 node và 4.786 cạnh. Các cạnh derived `MENTIONED_IN` và `RELATED` chiếm phần lớn trong lớp liên kết suy ra. Ví dụ triple sai cho thấy dù evidence được lưu, relation vẫn có thể bị đảo nghĩa; bước tiếp theo nên thêm kiểm tra entailment/contradiction hoặc rule kiểm tra hướng relation, thay vì chỉ kiểm tra evidence có mặt.
## 6. GraphRAG

Đã có `out/graph.json` và kết quả từng câu trong `out/bench_results.jsonl`. Graph JSON là **đồ thị đầy đủ** (1.284 node, 4.786 cạnh), không phải snapshot subgraph riêng cho q11.

### q11 — so sánh các trang được truy xuất

Ba gold pages của q11 là `graph-nexus-features-pdf-export`, `graph-nexus-about-security` và `graph-nexus-integrations-third-party-libraries`.

**Graph top pages (6):**
1. `graph-nexus-about-performance`
2. `graph-nexus`
3. `graph-nexus-features-pdf-export`
4. `graph-nexus-integrations-third-party-libraries`
5. `graph-nexus-about-security`
6. `graph-nexus-basics-architecture`

**Flat top-6:**
1. `graph-nexus-integrations-third-party-libraries`
2. `graph-nexus-about-security`
3. `graph-nexus-basics-architecture`
4. `graph-nexus`
5. `graph-nexus-features-chart-export`
6. `graph-nexus-features-pdf-export`

Cả Graph và Flat đều lấy đủ **3/3 gold pages** (recall **1,0**). Tuy nhiên, Graph trả lời rằng PDF export cần PDFKit và có thể dùng SVG-to-PDFKit, không nêu mâu thuẫn với trang PDF Export; score q11 là **0,5**. Flat cũng chọn một phía và đạt **0,5**. Wiki đạt **1,0** vì câu trả lời chỉ rõ tài liệu đưa ra hai mô tả trái ngược. Kết quả này minh họa rằng lấy đủ gold pages không đảm bảo mô hình tổng hợp đúng conflict.

| System | Score q11 | Gold-page recall | Số trang trả về |
|---|---:|---:|---:|
| flat | 0,5 | 1,0 | 6 |
| agentic | 0,5 | 0,667 | 4 |
| wiki | 1,0 | 1,0 | 12 |
| graph | 0,5 | 1,0 | 6 |
| hybrid | 0,5 | 1,0 | 6 |

### Hub cut-off

Code đặt `HUB_DEGREE = 40`, `hops = 2`, `MAX_FACTS = 40`, `MAX_PAGES = 6`. BFS duyệt cạnh vào và cạnh ra, bỏ qua `IN_SECTION`, `NEXT`, `MEMBER_OF`; node degree lớn hơn 40 vẫn có thể được đưa vào subgraph nhưng không được mở rộng tiếp, ngoại trừ seed luôn được mở rộng.

Đã có hai lần chạy đối chứng q11 với cùng graph, seed generation, `hops=2`, `hybrid=False`; chỉ thay `HUB_DEGREE`: 40 (cutoff bật) và 216 (cutoff tắt, cao hơn max degree 215). Khi bật cutoff, subgraph có **345 nodes / 781 edges**; khi tắt, **695 nodes / 2.052 edges**. Cả hai lần chọn cùng 6 pages, dùng **2.146 context tokens**, tạo cùng câu trả lời và cùng LLM usage (1 call, 2.079 input tokens, 43 output tokens; estimated cost **0,0056275 USD**). Cutoff giảm khoảng **50,4% nodes** và **61,9% edges** trong lần chạy này nhưng không thay đổi pages/context/answer, cũng không giúp phát hiện conflict q11. Đây là kết quả ablation đã chạy; không còn là hạng mục chưa thực hiện.
## 7. Benchmark

**Thiết lập:** 25 câu hỏi; generator `MODEL_STRONG=gpt-4o`; judge dùng cùng model và chi phí judge không tính vào chi phí hệ thống. Trong báo cáo này, cột `accuracy` là **điểm do judge model chấm trên bộ câu hỏi**, không phải độ đúng đã được xác minh độc lập bằng human review. Trace cho thấy một số câu bị abstain nhưng vẫn nhận judge score 1,0 (q02, q06, q10), nên chỉ số này cần được đọc thận trọng. Giá token: strong **2,5 / 10 USD trên 1M token vào/ra**; fast **0,15 / 0,6 USD trên 1M token vào/ra**. Giá lấy từ `PRICE_*` trong `.env`, có thể là placeholder nếu chưa cấu hình giá thực. Latency là `max(wall time, recorded LLM time)`; cache hit phát lại latency của lần gọi gốc.

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| closed_book | 20% | 0% | 1,85 | 1,0 | 52 / 76 | 0,0009 | 0 |
| flat | **92%** | 93% | 1,31 | 1,0 | 1.005 / 64 | 0,0031 | 0 |
| agentic | 80% | 92% | 3,32 | 2,2 | 2.354 / 112 | 0,0015 | 0 |
| wiki | 64% | 94% | 1,33 | 1,0 | 1.126 / 45 | 0,0033 | 0 |
| graph | 74% | 75% | 1,34 | 1,0 | 2.379 / 45 | 0,0064 | 0 |
| hybrid | 84% | **96%** | 1,35 | 1,0 | 2.531 / 56 | 0,0069 | 0 |

### 1. Hệ thống thắng theo loại câu

- `single_hop`: hybrid cao nhất **96%** (13 câu), flat đạt 92%. q13 là ví dụ hybrid đạt 1,0 trong khi flat đạt 0,5.
- `multi_hop`: flat cao nhất **100%** (4 câu); agentic 75%, wiki 75%, graph 62%, hybrid 75%. q06 đáng chú ý: flat đạt 1,0 nhưng graph và hybrid đều 0,0.
- `cross_component`: flat cao nhất **100%** (3 câu); agentic 50%, hybrid 50%, wiki 33%, graph 17%. q10: flat và agentic đạt 1,0, trong khi wiki, graph và hybrid đều 0,0.
- `aggregation`: flat, wiki, graph và hybrid cùng **75%** (2 câu); cỡ mẫu rất nhỏ.
- `conflict`: wiki đạt **100%**, nhưng chỉ có **1 câu** (q11), chưa đủ để kết luận tổng quát.
- `unanswerable`: flat, agentic, wiki, graph và hybrid đều **100%** (2 câu); closed_book 0%.

### 2. Recall có giải thích được accuracy không?

Không hoàn toàn. Hybrid có recall cao nhất **96%** nhưng accuracy **84%**; wiki recall **94%** nhưng accuracy **64%**. Graph recall **75%** và accuracy **74%**. Recall chỉ phản ánh việc lấy được gold page, không đo việc chọn đúng đoạn bằng chứng, xử lý mâu thuẫn và tổng hợp câu trả lời.

### 3. Điểm hòa vốn của wiki / graph

Dùng flat làm baseline. Công thức số câu để bù chi phí indexing tăng thêm bằng phần tiết kiệm truy vấn:

`N = indexing_cost / (cost_per_query_flat - cost_per_query_system)`.

Wiki tốn **0,0033 USD/câu**, cao hơn flat **0,0031 USD/câu**; graph tốn **0,0064 USD/câu**, cũng cao hơn flat. Mẫu số âm ở cả hai trường hợp, nên **không có điểm hòa vốn về chi phí token so với flat** nếu giữ nguyên đơn giá/cấu hình. Chi phí indexing một lần là **0,2703 USD (wiki)** và **1,1131 USD (graph)**, tổng cộng **1,3834 USD** theo giá cấu hình. Hai hệ thống chỉ có thể được biện minh bằng lợi ích khác như audit, cấu trúc tri thức hoặc khả năng bảo trì, không phải tiết kiệm chi phí truy vấn trong benchmark này.

### 4. Bootstrap confidence interval 95%

Tính bootstrap trên **25 điểm số theo từng câu hỏi** đã được cung cấp cho sáu hệ thống. Đơn vị resampling là câu hỏi; mỗi bootstrap sample lấy 25 câu có hoàn lại. Dùng **100.000 lần lặp**, seed **17**, và khoảng tin cậy percentile hai phía (phân vị 2,5%–97,5%). Metric ở đây là **điểm trung bình theo câu hỏi** (giữ nguyên các mức điểm 0 / 0,5 / 1 trong bảng per-question), không phải CI của một tỷ lệ nhị phân độc lập.

| Hệ thống | Mean score từ 25 điểm câu hỏi | Bootstrap CI 95% |
|---|---:|---:|
| `closed_book` | 20% | [10%, 32%] |
| `flat` | 92% | [84%, 98%] |
| `agentic` | 80% | [64%, 94%] |
| `wiki` | 64% | [48%, 78%] |
| `graph` | 74% | [58%, 88%] |
| `hybrid` | 84% | [72%, 94%] |

**Bootstrap ghép cặp so với flat:** lấy hiệu số `score(system, q) - score(flat, q)` trên đúng cùng 25 câu hỏi; mỗi lần bootstrap lấy lại 25 ID câu hỏi có hoàn lại. Dùng 100.000 lần lặp, seed 17, percentile CI hai phía. Các giá trị dưới đây là điểm phần trăm (pp), dương nghĩa là hệ thống tốt hơn flat.

| So sánh | Chênh lệch mean so với flat | Paired bootstrap CI 95% |
|---|---:|---:|
| `closed_book - flat` | -72 pp | [-84, -60] pp |
| `agentic - flat` | -12 pp | [-30, +4] pp |
| `wiki - flat` | -28 pp | [-46, -10] pp |
| `graph - flat` | -18 pp | [-34, -4] pp |
| `hybrid - flat` | -8 pp | [-22, +4] pp |

Trong mẫu 25 câu này, CI của `agentic - flat` và `hybrid - flat` chứa 0 nên chưa đủ bằng chứng bootstrap để kết luận điểm trung bình của hai hệ thống khác flat; CI của `wiki` và `graph` thấp hơn 0 trong phép so sánh này. Đây là CI mô tả trên bộ câu hỏi hiện tại, không chứng minh khả năng khái quát sang corpus khác.

### 5. Rà soát độc lập 5 câu từ output agentic

Đã đối chiếu 5 câu với trường `expected` trong `data/questions.json`, answer trong `bench_results.jsonl` và các trang nguồn được ghi trong output. Đây là **spot-check do ChatGPT thực hiện trên artifact**, không phải xác nhận của một người chấm độc lập tại lớp.

| Câu | Nội dung kiểm tra | Judge score | Rà soát | Nhận xét |
|---|---|---:|---:|---|
| q01 | Hàm kiểm tra WebGL | 1,0 | 1,0 | Agent dùng đúng `GraphNexus.webGLSupport()`. |
| q06 | Self-link có ảnh hưởng PageRank/degree không? | 1,0 | **0,0** | Agent abstain vì cho rằng thiếu bằng chứng, nhưng tài liệu `graph-nexus-features-self-links` nêu self-links không ảnh hưởng centrality và `degrees` không đếm self-links. Judge đã chấp nhận một câu abstain sai. |
| q11 | Mâu thuẫn dependency PDF export | 0,5 | 0,5 | Agent tránh chọn một phía nhưng không chỉ rõ mâu thuẫn giữa các trang. |
| q24 | Giá license theo developer seat | 1,0 | 1,0 | Không có giá trong tài liệu; agent abstain đúng. |
| q25 | Cài Nexus với Svelte | 1,0 | 1,0 | Không có hướng dẫn Svelte trong corpus; agent abstain đúng. |

Spot-check khớp điểm Judge ở **4/5 câu**. Trường hợp q06 cho thấy judge có thể chấm quá cao một câu abstain dù evidence đã có trong context/corpus. Đây là ví dụ cụ thể cho thiên lệch hoặc lỗi đánh giá của judge; cần người đánh giá thật xác nhận trước khi ghi là “manual review” theo yêu cầu học phần.

### 6. Giới hạn của đánh giá

Judge dùng cùng `gpt-4o` với generator có thể tạo thiên lệch cùng mô hình: cùng kiểu diễn giải, điểm mù hoặc xu hướng chấp nhận câu trả lời nghe hợp lý. Spot-check q06 cho thấy rủi ro này có thật. Cỡ mẫu vẫn chỉ **25 câu hỏi**; conflict n=1, aggregation n=2, unanswerable n=2. Vì vậy các tỷ lệ theo nhóm chỉ mang tính mô tả.

Có một chênh lệch cần lưu ý giữa hai artifact latency của hybrid: trung bình `latency_s` tính từ 25 dòng trong `bench_results.jsonl` là khoảng **0,79 giây**, trong khi `llm_seconds` trung bình khoảng **1,30 giây**; bảng tổng hợp `benchmark.md` ghi **1,35 giây**. Các hệ thống còn lại gần khớp giữa dữ liệu dòng và bảng tổng hợp. Nên giữ số trong `benchmark.md` làm số báo cáo chính cho đến khi xác nhận được cách ghi latency/cache của lần chạy hybrid.

## 8. Khuyến nghị

> *Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn flat RAG làm baseline triển khai trước, sau đó bổ sung hybrid/graph cho các luồng cần truy vấn quan hệ và truy vết tri thức.*

Flat đạt accuracy cao nhất toàn bộ **92%**, recall **93%**, latency **1,31 giây** và cost **0,0031 USD/câu**. Hybrid có recall cao nhất **96%** và accuracy **84%**, phù hợp làm hướng thử nghiệm khi ưu tiên độ phủ, nhưng cost **0,0069 USD/câu** cao hơn flat hơn hai lần. Wiki có ích khi cần tổng hợp kiến thức theo chủ đề hoặc phát hiện conflict, nhưng accuracy hiện tại chỉ **64%**. Trước khi đưa graph/hybrid vào production, cần cải thiện truy xuất subgraph và đánh giá lại q10, q14 (cross-component) và q06 (multi-hop); đồng thời kiểm tra thủ công các conflict và evidence nguồn.


## 9. Kết luận về độ hoàn chỉnh và dữ liệu còn thiếu

### Artifact đã được bổ sung và xác minh

Ba artifact runtime vừa được cung cấp đã lấp được phần lớn thiếu hụt trước đó:

- `out/triples.jsonl`: **1.038 triple đã qua lọc**, 104 source pages; đã thống kê relation và chọn được ví dụ triple hữu ích cùng một false positive ngữ nghĩa.
- `out/graph.json`: graph đầy đủ gồm **1.284 node, 4.786 cạnh**; số liệu node/edge và relation khớp bảng trong báo cáo.
- `out/bench_results.jsonl`: **150 bản ghi** (6 hệ thống × 25 câu), có answer, pages, score, reason, steps, calls, token, latency và cost. Đã dùng để phân tích q11, q24/q25 và rà soát 5 câu agentic.
- Trace agentic bổ sung: câu hỏi 3D view/map mode xác nhận action `search`, `added=0` và abstention dù triple tương ứng tồn tại trong knowledge base; trace điều hướng tùy chỉnh xác nhận action `follow_links`.
- Kết quả hub-cutoff ablation q11: có số liệu subgraph, pages, context tokens, LLM usage và cost cho cả hai cấu hình.
- CSV review q01–q05: đã có judge score và AI score/review notes; các trường `manual_score_0_to_1`, `agrees_with_judge`, `review_notes` vẫn trống nên chưa được tính là human review hoàn tất.

### Các phần vẫn cần bổ sung để nộp hoàn chỉnh

1. **Agentic trace thực tế:** đã có trace cho câu 3D/map (action `search`) và câu hỏi điều hướng tùy chỉnh (action `follow_links`). Benchmark JSONL ban đầu vẫn không lưu trace cho toàn bộ 25 câu, nên muốn audit sâu hơn các câu khác cần xuất trace tương ứng; tuy nhiên minh chứng `follow_links` đã được đáp ứng.
2. **Triple rejection rate:** cần log candidate triples trước lọc hoặc summary số lượng trước/sau theo từng lý do. `triples.jsonl` chỉ chứa triple đã chấp nhận nên không có mẫu số để tính phần trăm bị loại.
3. **GraphRAG subgraph và hub ablation:** đã chạy xong q11 với cùng graph, seed generation, `hops=2`, `hybrid=False`; chỉ thay `HUB_DEGREE` (40 so với 216 để vô hiệu hóa cutoff). Khi bật cutoff: 345 nodes, 781 edges; khi tắt: 695 nodes, 2.052 edges. Cả hai lần đều chọn cùng 6 pages, dùng 2.146 context tokens và sinh câu trả lời giống nhau. Chi phí ước tính đều là 0,0056275 USD (1 call, 2.079 input tokens, 43 output tokens). Cutoff giảm khoảng **50,4% số node** và **61,9% số cạnh** được khám phá, nhưng trong lần chạy này không cải thiện việc phát hiện mâu thuẫn q11: agent vẫn chỉ chọn claim PDFKit và bỏ qua phát biểu đối lập ở trang PDF Export. Hạng mục ablation đã hoàn thành.
4. **Manual review theo yêu cầu học phần:** CSV bổ sung cho q01–q05 hiện đã có `ai_score_0_to_1` và `ai_review_notes`, nhưng `manual_score_0_to_1`, `agrees_with_judge`, `review_notes` vẫn để trống. Do đó đây là AI-assisted review, chưa phải human review.

   | Question | Judge score | AI score | AI review |
   |---|---:|---:|---|
   | q01 | 1.00 | 1.00 | Đúng method `GraphNexus.webGLSupport()`. |
   | q02 | 0.50 | 0.75 | Đúng method và thời điểm gọi; trừ điểm vì nêu thêm các lý do chưa được hỗ trợ. |
   | q03 | 1.00 | 1.00 | Đủ hai ý: organic và force-directed. |
   | q04 | 1.00 | 1.00 | Đúng lens cho circular combo, grid cho rectangular combo. |
   | q05 | 1.00 | 1.00 | Đúng hành vi mặc định và cách bật `selfLinks`. |

   Điểm trung bình trên 5 câu: judge **0,90**, AI review **0,95**. Chỉ q02 có chênh lệch (AI cao hơn judge 0,25); AI review nhận xét câu trả lời có phần giải thích thêm chưa được evidence hỗ trợ. Không gán các điểm AI này vào cột `manual_score_0_to_1`. Nếu rubric yêu cầu human review, người đánh giá thật vẫn cần điền `manual_score_0_to_1`, `agrees_with_judge` và `review_notes`.
5. **Audit toàn bộ lint:** cần `data/wiki/_lint.md` và các trang wiki đã compile để kiểm tra đầy đủ 10 dòng lint; hiện chỉ có số tổng hợp `conflict_lines = 10`.
6. **Giá token:** cần xác nhận bốn biến `PRICE_STRONG_IN`, `PRICE_STRONG_OUT`, `PRICE_FAST_IN`, `PRICE_FAST_OUT` thực tế tại thời điểm chạy. Benchmark ghi strong **2,5/10** và fast **0,15/0,6 USD trên 1M token vào/ra**, trong khi `.env.example` và mặc định code hiện tại là strong **2/10**, fast **0,10/0,50**. Không gửi API key hoặc secret.

### Lệnh tái tạo các artifact còn thiếu

```bash
# Xuất trace: sửa/chạy script để lưu cả result["trace"],
# không chỉ result["steps"].
python -m kb.agentic_rag "How do I switch WebGL off and force canvas rendering, and when must I do it?"
python -m kb.agentic_rag "How much does a commercial Nexus license cost per developer seat?"

# Chạy GraphRAG q11 và lưu subgraph (seeds, nodes, edges, pages).
python -m kb.graph_rag "Does PDF export in Nexus require any third-party library?"

# Chạy thêm một lần với hub cut-off tắt để so sánh cùng q11.
# Giữ nguyên graph, hops, prompt và model; chỉ thay đổi hub cut-off.
```

Các lệnh trên là hướng dẫn tái tạo, không phải khẳng định rằng các lần chạy đối chứng đã được thực hiện. Các phần chưa có artifact vẫn được đánh dấu là giới hạn, không điền số liệu suy đoán.


## 10. Phân tích batch Agentic RAG trace bổ sung (01/12/2026)

### 10.1. Tổng quan batch

Batch mới có **27 bản ghi trace**: 26 lượt hỏi đáp theo bộ câu hỏi và 1 câu hỏi điều hướng tùy chỉnh. Trong 26 lượt hỏi đáp, có một câu hỏi về khả năng kết hợp 3D view với map mode xuất hiện hai lần (một trace không có `question_id` và một trace `q10`), vì vậy không xem đây là hai câu hỏi độc lập.

| Chỉ số | Số lượng |
|---|---:|
| Tổng bản ghi trace | 27 |
| Trace hỏi đáp có `sufficient=true` | 11 |
| Trace hỏi đáp có `sufficient=false` | 15 |
| Câu hỏi điều hướng tùy chỉnh | 1 |
| Trace `follow_links` được ghi nhận (ngoài 26 lượt hỏi đáp) | 1 |

Trong 26 bản ghi hỏi đáp, có **11/26 = 42,3%** trace `sufficient=true` và **15/26 = 57,7%** trace `sufficient=false` (abstain). Câu hỏi điều hướng tùy chỉnh là bản ghi riêng, không được cộng vào 26 lượt hỏi đáp và không làm tăng số trace `sufficient=true` trong thống kê này.

**Lưu ý về judge score và output thực tế:** điểm `score`/`accuracy` trong benchmark là kết quả judge model chấm, không phải xác nhận độc lập rằng agent đã trả lời đúng. Trong batch trace, q02, q06 và q10 đều có output thực tế là abstention, trong khi judge score tương ứng vẫn là **1,0**. Vì vậy, cần báo cáo đây là *judge-scored accuracy* và nêu rõ hiện tượng judge false-positive/không nhất quán với trạng thái abstain; không dùng các điểm 1,0 này làm bằng chứng về câu trả lời đúng đã được xác minh.

### 10.2. Trace xác nhận `follow_links`

Câu hỏi điều hướng tùy chỉnh yêu cầu liệt kê các trang được liên kết từ `graph-nexus-features-pdf-export`. Agent thực hiện:

1. `follow_links` với argument `graph-nexus-features-pdf-export`, thêm 1 trang.
2. `answer`, đánh dấu `sufficient=true`.

Kết quả liệt kê 4 trang:
- `graph-nexus-api` — Nexus API Index
- `graph-nexus-best-practices-cross-origin-images-cors` — Cross-Origin Images (CORS)
- `graph-nexus-features-chart-export` — Chart Export
- `graph-nexus-features-right-to-left-text` — Right-to-Left Text

Đây là bằng chứng trace trực tiếp cho thấy agent đã gọi `follow_links` và sử dụng kết quả điều hướng để trả lời. Nó bổ sung bằng chứng còn thiếu ở mục trace thực tế trong phần 9.

### 10.3. Các trường hợp abstain đáng chú ý

| Câu hỏi | Số bước | Trang đã truy xuất / vấn đề thể hiện trong trace | Nhận định |
|---|---:|---|---|
| 3D view + map mode (trace không mã và q10) | 1 | Tìm kiếm không thêm evidence (`added=0`) | Abstain phù hợp với context thực tế của lượt chạy, nhưng đối chiếu triple `INCOMPATIBLE_WITH` đã có trong KB cho thấy đây là retrieval/context-injection miss, không hẳn thiếu tri thức trong KB. |
| q04 — bố trí trong circular/rectangular combo | 4 | Có `graph-nexus-basics-combos`; trace xác nhận đã tìm thấy `lens` nhưng tiếp tục đòi chi tiết ngoài câu hỏi | False abstention do tiêu chí sufficiency quá chặt hoặc planner diễn giải sai yêu cầu; câu hỏi chỉ cần hai default arrangement, không yêu cầu liệt kê mọi arrangement method. |
| q12 — font khi export PDF | 3 | Có các trang PDF export, fonts, right-to-left text | Agent nêu thiếu thông tin cụ thể về CJK/Chinese dù trace cho biết tài liệu có đề cập CJK được ghi thành `?`; cần kiểm tra evidence span và câu trả lời mong đợi. |
| q14 — khác biệt migration React và JavaScript | 3 | Có các trang migration JS và React | Có đủ trang liên quan nhưng agent không tổng hợp đối chiếu; đây là dấu hiệu yếu ở cross-document synthesis. |
| q16 — serialize và khôi phục aggregate links | 3 | Có trang aggregate links, API signatures và example | Agent không xác định được liệu serialization giữ options/event handler; cần kiểm tra tài liệu và expected answer trước khi kết luận KB thiếu. |
| q02 — tắt WebGL và thời điểm cần làm | 2 | Có trang WebGL, performance và architecture | Agent tìm được phương thức nhưng vẫn abstain vì không nhận ra evidence về thời điểm; đối chiếu với câu trả lời Flat trước đó cho thấy cần kiểm tra evidence selection và sufficiency gate. |
| q06 — self-links ảnh hưởng PageRank/degree? | 2 | Có trang centrality, example centrality và self-links | Cross-page synthesis chưa đạt; phù hợp với nhận xét trước đó rằng agentic abstain dù đã truy xuất các trang liên quan. |
| q23 — combos tăng tốc layout và arrangement circular | 2 | Có performance, combos, layout basics | Câu hỏi gồm hai vế; agent chỉ tập trung vào vế giải thích hiệu năng và bỏ sót vế arrangement. Cần đánh giá khả năng xử lý câu hỏi nhiều ý. |
| q07, q13, q21 | 2 mỗi câu | Có các trang centrality, migration, WebGL | Các câu hỏi yêu cầu tổng hợp/chi tiết cụ thể; agent không chuyển evidence thành câu trả lời. Cần kiểm tra span được đưa vào context trước khi gán lỗi cho dữ liệu. |

### 10.4. Các câu trả lời thành công trong batch

Các trace `sufficient=true` gồm q01, q03, q05, q08, q09, q15, q17, q18, q19, q20 và q22, cùng câu hỏi điều hướng tùy chỉnh. Những nhóm kiến thức được trả lời thành công bao gồm:
- API kiểm tra WebGL, layout mặc định và self-links.
- Hành vi map mode với Leaflet và open combos.
- Thông số camera 3D.
- Chính sách beta/deprecation.
- TypeScript migration, thông tin phiên bản và `getAggregateInfo()`.

Các câu trả lời này là kết quả được ghi trong trace; chưa đồng nghĩa với việc đã được human reviewer xác nhận toàn bộ. Riêng q17 (đánh giá mức an toàn khi đưa beta aggregate links vào production) và q19 (các phương án sửa lỗi TypeScript) nên được đối chiếu expected answer/evidence span nếu dùng làm ví dụ chất lượng cao trong báo cáo.

### 10.5. Cập nhật đánh giá Agentic RAG

Batch này củng cố ba kết luận:

1. **Tool navigation đã có bằng chứng thực thi:** `follow_links` được gọi rõ ràng và trả về danh sách liên kết chính xác trong câu hỏi điều hướng tùy chỉnh.
2. **Abstention vẫn còn false abstention:** q04 là ví dụ rõ nhất vì agent xác nhận được `lens` nhưng vẫn đòi thêm thông tin không cần thiết; q02 và q06 cũng có dấu hiệu tương tự khi các trang phù hợp đã xuất hiện trong danh sách retrieval.
3. **Điểm nghẽn nằm ở tổng hợp và kiểm tra đủ bằng chứng:** các câu hỏi nhiều tài liệu hoặc nhiều vế (q12, q14, q16, q23) thường khiến agent nêu thiếu thông tin thay vì tổng hợp các evidence đã truy xuất.

Do đó, hướng cải thiện nên ưu tiên:
- Đánh giá `sufficiency` theo từng ý nhỏ của câu hỏi, thay vì yêu cầu một loại xác nhận không được hỏi.
- Tách câu hỏi compound thành các sub-question và kiểm tra evidence coverage cho từng sub-question.
- Trước khi abstain, rà soát lại evidence đã có trong context và các trang liên quan đã truy xuất; tránh tiếp tục tìm kiếm lặp lại cùng một truy vấn khi `added=0`.
- Lưu trace kèm evidence spans/source IDs để phân biệt lỗi retrieval, lỗi context construction, lỗi reasoning và lỗi sufficiency gate.

**Lưu ý về số liệu:** thống kê trên chỉ áp dụng cho batch trace vừa nhận. Không cộng trực tiếp vào benchmark 150 dòng hoặc dùng thay thế điểm judge/AI/manual review; đây là một batch trace khác và chưa có điểm chấm tương ứng.


## 11. Kết quả lint: conflicts found while compiling

### 11.1. Tổng quan

Lint phát hiện **9 nhóm kiểm tra**. Trong đó:
- **6 nhóm có nội dung conflict được báo cáo:** `combos`, `data-loading`, `dependencies-security`, `getting-started` (2 conflict), `map-mode`, `time`.
- **3 nhóm không tìm thấy conflict:** `aggregate-links`, `build-typescript`, `graph-analysis`.

Lưu ý: `getting-started` xuất hiện **2 conflict riêng biệt**, vì vậy tổng cộng có **7 dòng conflict** trên 6 nhóm lint.

### 11.2. Chi tiết kết quả lint

| Nhóm lint | Kết quả | Nội dung được lint báo cáo |
|---|---|---|
| `aggregate-links` | Không có conflict | `CONFLICT: None found.` |
| `build-typescript` | Không có conflict | `CONFLICT: None found.` |
| `combos` | Có conflict | Combo mặc định được tạo ở trạng thái đóng và có thể mở bằng option `open` [graph-nexus-basics-combos] **vs** không thể kéo node hoặc mở combo trong map mode [graph-nexus-basics-map-mode]. |
| `data-loading` | Có conflict | Nexus không có runtime dependencies [site] **vs** `GraphNexus.create()` luôn trả về Promise và graph sử dụng async functions [graph-nexus-best-practices-asynchronous-javascript]. |
| `dependencies-security` | Có conflict | Một số nguồn nói Graph Nexus không có runtime dependencies [graph-nexus-installing-installing-graph-nexus] [site] **vs** một số tính năng như map mode và PDF export cần third-party plugins [graph-nexus-about-security] [graph-nexus-integrations-third-party-libraries]. |
| `getting-started` (1) | Có conflict | Nexus có thêm dependencies cho map mode và PDF export [graph-nexus-installing-using-graph-nexus-with-plain-javascript] **vs** Nexus không có runtime dependencies [site]. |
| `getting-started` (2) | Có conflict | GraphNexus cung cấp troubleshooting tips cho asynchronous JavaScript [graph-nexus] **vs** không có đề cập troubleshooting trong các ngữ cảnh ngoài tài liệu này [site]. |
| `graph-analysis` | Không có conflict | Lint không tìm thấy mâu thuẫn giữa các nguồn về cách triển khai hoặc tác động của centrality measures và graph engine. |
| `map-mode` | Có conflict | Nexus có thêm dependencies cho map mode [graph-nexus-installing-using-graph-nexus-with-plain-javascript] **vs** Nexus không có third-party runtime dependencies bắt buộc [graph-nexus-integrations-third-party-libraries]. Chính kết quả lint cũng nêu khả năng đây là khác biệt giữa dependency bắt buộc ở core và plugin/import cần cho một số tính năng. |
| `time` | Có conflict | Ngày tháng được diễn giải theo UTC [graph-nexus-timeline-js-time-zones] **vs** sử dụng local time hoặc tùy chọn hiển thị theo local time [graph-nexus-features-time-zones]. |

### 11.3. Phân loại và diễn giải

Các conflict không đồng nhất về bản chất; cần tránh xem tất cả là mâu thuẫn trực tiếp giữa hai phát biểu:

1. **Khác phạm vi áp dụng — `combos`:** một nguồn mô tả trạng thái mặc định và option mở combo trong chế độ thông thường; nguồn còn lại nói về giới hạn thao tác trong map mode. Hai phát biểu có thể cùng đúng trong hai ngữ cảnh khác nhau. Cần làm rõ điều kiện mode khi chuẩn hóa claim.
2. **Khác khái niệm — `data-loading`:** việc API trả Promise hoặc sử dụng async functions không tự động chứng minh thư viện có runtime dependencies bên ngoài. Đây có thể là nhầm lẫn giữa bất đồng bộ trong API và dependency runtime.
3. **Cần phân biệt core và feature plugins — `dependencies-security`, `getting-started` (1), `map-mode`:** “không có runtime dependencies” có thể nói về dependency mặc định của core package, trong khi map mode/PDF export có thể cần plugin hoặc import bổ sung. Các phát biểu cần được chuẩn hóa theo phạm vi: core installation, optional feature, plugin và dependency bắt buộc.
4. **Khác phạm vi tài liệu — `getting-started` (2):** việc một trang có troubleshooting tips không nhất thiết mâu thuẫn với trang khác không đề cập nội dung đó. “Không tìm thấy đề cập” không tương đương với “không tồn tại”.
5. **Có thể khác chế độ thời gian — `time`:** UTC và local time có thể là hai cách diễn giải/hiển thị tùy cấu hình hoặc API. Cần giữ lại điều kiện và ngữ cảnh của từng tài liệu thay vì gộp thành một claim chung.

### 11.4. Tác động đến Knowledge Base và hướng xử lý

- Không xóa một trong hai claim chỉ dựa trên nhãn `CONFLICT`; cần kiểm tra source span và điều kiện áp dụng.
- Chuẩn hóa claim có thuộc tính ngữ cảnh, ví dụ `mode=map`, `scope=core|feature`, `dependency_type=runtime|optional_plugin`, `timezone=UTC|local`.
- Phân biệt **mâu thuẫn thực sự** với **khác phạm vi**, **khác định nghĩa** và **không có thông tin**.
- Với các phát biểu phủ định kiểu “không có dependencies” hoặc “không có troubleshooting”, cần xác định phạm vi tài liệu và đối tượng được nói đến; không suy rộng việc một trang không đề cập thành kết luận toàn cục.
- Giữ nguyên kết quả lint thô để phục vụ audit; ghi thêm nhãn phân loại/giải thích ở tầng xử lý sau lint, không ghi đè output gốc.

**Kết luận:** lint cho thấy các điểm cần rà soát tập trung ở combo/map mode, khái niệm runtime dependency và plugin, phạm vi nội dung troubleshooting, cùng cách diễn giải UTC/local time. Ba nhóm `aggregate-links`, `build-typescript` và `graph-analysis` không ghi nhận conflict trong lần chạy này. Các phân loại nguyên nhân ở mục 11.3 là diễn giải dựa trên nội dung lint được cung cấp, chưa phải kết luận đã xác minh trực tiếp toàn bộ source documents.
