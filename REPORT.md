# Báo cáo Lab Day 17 — Agent Knowledge Base

**Họ tên:** Nguyễn Xuân Dương · **MSSV:** 2A2020603955  
**Provider / model:** `LLM_PROVIDER=openai` · `MODEL_STRONG=gpt-4o` · `MODEL_FAST=gpt-4o-mini`

> Báo cáo này dùng số liệu benchmark, indexing và trích dẫn đã đối chiếu với tài liệu nguồn. Những nội dung cần đọc trực tiếp từ trace hoặc output nhưng chưa có dữ liệu được đánh dấu **[CẦN BỔ SUNG]** thay vì tự suy đoán.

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

| Câu | Số bước | Chuỗi hành động | Dừng vì |
|---|---:|---|---|
| Dừng ngay bước 1 | **[CẦN BỔ SUNG]** | **[CẦN BỔ SUNG]** | **[CẦN BỔ SUNG]** |
| Phải `follow_links` | **[CẦN BỔ SUNG]** | **[CẦN BỔ SUNG]** | **[CẦN BỔ SUNG]** |
| q24 hoặc q25 | **[CẦN BỔ SUNG]** | **[CẦN BỔ SUNG]** | **[CẦN BỔ SUNG]** |

Agentic trung bình **2,2 LLM calls/câu**, so với flat **1,0**: tăng **1,2 calls/câu (120%)**. Input tokens tăng từ **1.005 lên 2.354** (**+1.349; +134,2%**); output tokens tăng từ **64 lên 112** (**+48; +75%**). Agentic đạt accuracy 80%, thấp hơn flat 92%; thêm vòng truy xuất không tự động cải thiện chất lượng.

## 4. Compiled wiki

- **Lint conflict:** `_lint.md` có 10 dòng chứa `CONFLICT:`; 3 dòng ghi `None found.`, còn 7 dòng nêu bất đồng thực sự cần kiểm tra. Ví dụ một dòng trong output lint:
  > `dependencies-security`: CONFLICT: While some documentation suggests that Graph Nexus has no runtime dependencies [graph-nexus-installing-installing-graph-nexus] [site], other sources explicitly mention that certain features such as map mode and PDF exports do require third-party plugins [graph-nexus-about-security] [graph-nexus-integrations-third-party-libraries].
- **Đối chiếu cụ thể về PDF export:** hai trang nguồn nêu:
  - `graph-nexus-features-pdf-export.md`: “None. The PDF writer is built into Nexus, so there is nothing extra to install, import or load with a script tag.”
  - `graph-nexus-integrations-third-party-libraries.md`: “PDF export uses PDFKit and can also use SVG-to-PDFKit.”

  Hai câu trên mâu thuẫn về việc PDF export có cần thư viện ngoài hay không. Trang Platforms and Dependencies nói rõ PDFKit là một thư viện dùng cho tính năng PDF export; trang PDF Export khẳng định writer được tích hợp sẵn. Cần giữ nguyên cả hai trích dẫn khi báo cáo conflict, không tự chọn một nguồn là đúng.
- **Chi phí index wiki:** 132 LLM calls; **202.529 input / 34.291 output tokens**; 488,2 giây; **0,2703 USD**.
- Kết quả compile: **110 pages**, **22 topics**, **16 duplicates**, **10 dòng trong `_lint.md` có chuỗi `CONFLICT:`**. Tuy nhiên, 3 dòng chỉ ghi `None found.`; có **7 dòng thực sự nêu bất đồng** cần kiểm tra trên trang nguồn.

Wiki đạt gold-page recall **94%**, nhưng accuracy chỉ **64%**. Lấy được trang chứa đáp án chưa đủ: hệ thống vẫn có thể tổng hợp sai, bỏ sót điều kiện hoặc xử lý mâu thuẫn chưa tốt. Nhóm `cross_component` chỉ đạt 33% dù recall tổng thể cao, cho thấy cần xem trace từng câu để xác định bằng chứng được dùng.

## 5. Knowledge graph

### Thống kê node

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

### Thống kê quan hệ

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

- **Chi phí indexing graph:** 110 LLM calls; **147.124 input / 74.525 output tokens**; 682,0 giây; **1,1131 USD**.
- **Tổng chi phí indexing Wiki + Graph:** **1,3834 USD** theo giá cấu hình.
- **Tỉ lệ triple bị loại:** sai ontology **[CẦN BỔ SUNG: số triple thô và số bị loại do relation/type]**; sai evidence **[CẦN BỔ SUNG: số triple bị loại do `evidence_ok`]**. Không thể suy ra hai tỉ lệ này từ số node/cạnh cuối cùng.
- **Ba triple hữu ích nhất:** **[CẦN BỔ SUNG: trích từ `out/triples.jsonl`, kèm `source` và `evidence`]**.
- **Một triple sai lọt qua bộ lọc:** **[CẦN BỔ SUNG: chọn triple, kiểm tra trang nguồn và giải thích vì sao evidence vẫn vượt bộ lọc]**.

Graph có 1.284 node và 4.786 cạnh. Hai quan hệ derived lớn nhất là `MENTIONED_IN` (1.371) và `RELATED` (1.040), giúp nối entity với trang và nối các trang có chung khái niệm. Tuy nhiên, số cạnh lớn không đảm bảo subgraph được truy xuất cho câu hỏi chứa đúng các quan hệ cần thiết.

## 6. GraphRAG

- **q11:** trang lọt vào subgraph: **[CẦN BỔ SUNG: lấy từ trace hoặc kết quả GraphRAG]**. So với top-6 của flat: **[CẦN BỔ SUNG: đối chiếu danh sách slug]**. Điểm q11: flat **0,5**, graph **0,5**, wiki **1,0**, hybrid **0,5**.
- **Bỏ hub cut-off:** **[CẦN BỔ SUNG: chạy lại q11 có/không hub cut-off, ghi số node/edge và chất lượng câu trả lời]**.

Graph đạt accuracy **74%**, gold-page recall **75%**, latency **1,34 giây/câu**, cost **0,0064 USD/câu**. Hybrid nâng recall lên **96%** nhưng accuracy chỉ **84%**. Điều này cho thấy tăng độ phủ subgraph và kết hợp retrieval chưa đảm bảo bằng chứng được chọn đúng hoặc suy luận chính xác.

## 7. Benchmark

**Thiết lập:** 25 câu hỏi; generator `MODEL_STRONG=gpt-4o`; judge dùng cùng model và chi phí judge không tính vào chi phí hệ thống. Giá token: strong **2,5 / 10 USD trên 1M token vào/ra**; fast **0,15 / 0,6 USD trên 1M token vào/ra**. Giá lấy từ `PRICE_*` trong `.env`, có thể là placeholder nếu chưa cấu hình giá thực. Latency là `max(wall time, recorded LLM time)`; cache hit phát lại latency của lần gọi gốc.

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

**Lưu ý phương pháp:** các khoảng trong bảng là bootstrap CI riêng cho điểm trung bình của từng hệ thống. README yêu cầu bootstrap trên **hiệu số điểm giữa hai hệ thống theo cùng mẫu câu hỏi**; vì vậy bảng này chưa thay thế phép so sánh ghép cặp cần báo cáo. Với cỡ mẫu 25, khoảng tin cậy còn rộng; không nên diễn giải chênh lệch nhỏ là có ý nghĩa thống kê.

### 5. Kiểm tra tay và giới hạn

- Kiểm tra tay 5 câu: **[CẦN BỔ SUNG: ghi 5 ID, câu trả lời hệ thống, đánh giá thủ công và số câu đồng ý với judge.]**
- Judge dùng cùng `gpt-4o` với generator có thể tạo thiên lệch cùng mô hình: cùng kiểu diễn giải, điểm mù hoặc xu hướng chấp nhận câu trả lời nghe hợp lý. Nên bổ sung đánh giá thủ công hoặc judge độc lập.
- Giới hạn: chỉ **25 câu hỏi**; nhiều nhóm ít mẫu (conflict n=1; aggregation n=2; unanswerable n=2); kết quả là một lần chạy được cung cấp; giá token phụ thuộc `PRICE_*` và có thể là placeholder. Chênh lệch nhỏ không nên được xem là có ý nghĩa thống kê.

## 8. Khuyến nghị

> *Với một bộ tài liệu SDK thật của công ty, tôi sẽ chọn flat RAG làm baseline triển khai trước, sau đó bổ sung hybrid/graph cho các luồng cần truy vấn quan hệ và truy vết tri thức.*

Flat đạt accuracy cao nhất toàn bộ **92%**, recall **93%**, latency **1,31 giây** và cost **0,0031 USD/câu**. Hybrid có recall cao nhất **96%** và accuracy **84%**, phù hợp làm hướng thử nghiệm khi ưu tiên độ phủ, nhưng cost **0,0069 USD/câu** cao hơn flat hơn hai lần. Wiki có ích khi cần tổng hợp kiến thức theo chủ đề hoặc phát hiện conflict, nhưng accuracy hiện tại chỉ **64%**. Trước khi đưa graph/hybrid vào production, cần cải thiện truy xuất subgraph và đánh giá lại q10, q14 (cross-component) và q06 (multi-hop); đồng thời kiểm tra thủ công các conflict và evidence nguồn.


## 9. Dữ liệu cần bổ sung trước khi nộp

Các nội dung dưới đây chưa thể hoàn thiện chỉ từ số liệu hiện có. Cần lấy đúng artifact/trace tương ứng, không tự điền:

- [ ] **Agentic trace:** cung cấp trace cho trường hợp dừng ngay bước 1, trường hợp phải gọi `follow_links`, và q24/q25; ghi số bước, hành động, tài liệu được mở và lý do dừng.
- [ ] **Kiểm tra conflict:** kiểm tra thêm các conflict còn lại trong 7 dòng lint có bất đồng thực sự.
- [ ] **Triple validation:** số triple đầu vào, số bị loại theo từng lý do ontology/evidence, ba triple hữu ích có source/evidence, và một triple sai lọt qua lọc có phân tích.
- [ ] **GraphRAG q11:** subgraph thực tế, danh sách slug top-6 của flat và phép đối chiếu evidence.
- [ ] **Hub cut-off:** chạy đối chứng có/không có hub cut-off, giữ nguyên các điều kiện còn lại và lưu node/edge, recall, điểm câu trả lời.
- [ ] **Manual review 5 câu:** ghi ID, output, tiêu chí đánh giá, kết luận người đánh giá và so sánh với judge tự động.
- [ ] **Giá token:** xác nhận các giá `PRICE_*` trong `.env` là giá thực tế hay placeholder.
