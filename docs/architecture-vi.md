# Kiến trúc hệ thống

[Quay lại README](../README.md) · [English version](architecture.md)

LEO Video Creator là hệ thống tạo video bền vững theo hướng âm thanh là nguồn dữ liệu chính
(`audio-first`). Một yêu cầu độc lập với giao thức truyền tải được chuyển thành đặc tả công việc
(`JobSpec`) bất biến, định danh bằng nội dung. Pipeline kiểm tra từng kết quả có cấu trúc, lưu các
artifact có kiểm tra toàn vẹn, và có thể tiếp tục sau khi worker hoặc thao tác gọi dịch vụ trả phí bị
lỗi.

Tài liệu này mô tả hiện trạng triển khai trong `video_pipeline/` và `storage/`, bao gồm luồng điều
khiển, luồng dữ liệu, các thực thể được lưu, quy tắc phục hồi và ranh giới triển khai.

## Mục lục

- [Ý tưởng kiến trúc cốt lõi](#ý-tưởng-kiến-trúc-cốt-lõi)
- [Ngữ cảnh hệ thống](#ngữ-cảnh-hệ-thống)
- [Luồng điều khiển và dữ liệu đầu-cuối](#luồng-điều-khiển-và-dữ-liệu-đầu-cuối)
- [Vòng đời yêu cầu và công việc](#vòng-đời-yêu-cầu-và-công-việc)
- [Mô hình thực thể dữ liệu](#mô-hình-thực-thể-dữ-liệu)
- [DAG các giai đoạn pipeline](#dag-các-giai-đoạn-pipeline)
- [Luồng media và mốc thời gian](#luồng-media-và-mốc-thời-gian)
- [Cấu trúc artifact và trạng thái](#cấu-trúc-artifact-và-trạng-thái)
- [Lưu trữ và phục hồi](#lưu-trữ-và-phục-hồi)
- [Ranh giới provider và render](#ranh-giới-provider-và-render)
- [Mô hình triển khai](#mô-hình-triển-khai)
- [Bản đồ mã nguồn](#bản-đồ-mã-nguồn)

## Ý tưởng kiến trúc cốt lõi

### 1. Âm thanh là nguồn dữ liệu chính

Hệ thống phân tích bằng chứng, tạo nội dung biên tập và kiểm tra lời thoại trước khi lập kế hoạch
hình ảnh. Mỗi cảnh hình ảnh được gắn với một đoạn lời thoại thay vì được tạo độc lập:

```text
bằng chứng -> bản tóm tắt nội dung -> lời thoại -> kế hoạch hình ảnh -> TTS -> cảnh video
```

Cách này giữ kịch bản, phụ đề, tiêu đề, phần nhấn mạnh và ảnh nguồn trên cùng một hợp đồng dữ liệu.

### 2. Mọi ranh giới đều được kiểm tra

AI đề xuất nội dung có cấu trúc, nhưng schema Pydantic và các validator ở tầng prompt mới quyết định
kết quả có được tiếp tục hay không. Phản hồi provider được giới hạn bởi schema; tham chiếu ảnh, ngôn
ngữ lời thoại, ánh xạ ảnh nguồn, số cảnh tóm tắt và giới hạn thời lượng đều được kiểm tra.

### 3. Tệp là các checkpoint kỹ thuật

JSON của từng giai đoạn, clip TTS, clip cảnh và media cuối nằm trong kho artifact. Trạng thái
LangGraph chỉ giữ job ID và tên các node đã hoàn tất. Biên nhận (`receipt`) của giai đoạn liên kết
fingerprint của đặc tả công việc, fingerprint các phụ thuộc trực tiếp và fingerprint đầu ra.

### 4. Định danh công việc xác định tất cả

Hai lần gửi giống nhau sẽ có cùng `job_id`. Định danh được băm từ `JobSpec` dạng JSON chuẩn hóa, bao
gồm tên và SHA-256 của đầu vào, trường yêu cầu, metadata nguồn, cài đặt sinh dữ liệu, `revision` và
`PIPELINE_VERSION`. Snapshot cài đặt cố định loại trừ credential, base URL provider, cloud
project/location/region, HTTP timeout, số lần retry và các giới hạn đồng thời TTS/render.

### 5. Nội dung tóm tắt là một nhánh riêng

Lời thoại biên tập và quy tắc một-ảnh-một-cảnh vẫn độc lập với bốn cảnh tóm tắt. Các ý chính được
trích từ toàn bộ bằng chứng, chuyển thành `SummaryPlan`, và chỉ được trộn vào khi dựng âm thanh và
cảnh hình ảnh.

```text
mở đầu biên tập + các đoạn chi tiết + 0/4 cảnh tóm tắt + cảnh đóng do renderer sở hữu
```

### 6. Adapter thay thế được đặt sau các hợp đồng ổn định

Google, OpenAI, Anthropic và OpenRouter triển khai giao diện provider. Pillow xử lý bố cục khung
hình, FFmpeg xử lý media và `ffprobe` kiểm tra media đầu ra. Hợp đồng công việc và artifact không phụ
thuộc vào một nhà cung cấp AI cụ thể.

## Ngữ cảnh hệ thống

Package công khai là điểm vào cho CLI, Python, FastAPI, Dagster, Airflow và các hệ thống tích hợp
khác. Bên tiêu thụ gửi `VideoJobRequest` hoặc mapping; không gọi trực tiếp mã provider hay FFmpeg.

```mermaid
flowchart LR
    CLI["CLI / shell / JSON metadata"]
    APP["Python / FastAPI / Dagster / Airflow"]
    REQ["VideoJobRequest<br/>mô hình truyền tải bất biến"]
    API["VideoCreator<br/>submit / execute / run / deliver"]
    SVC["VideoService<br/>định danh / khóa / vòng đời"]
    PIPE["VideoPipeline<br/>DAG các giai đoạn LangGraph"]

    subgraph External["Hệ thống bên ngoài"]
        LLM["Provider LLM / thị giác"]
        TTS["Provider giọng nói"]
        MEDIA["Pillow / font / FFmpeg / ffprobe"]
    end

    subgraph Durable["Lưu trữ bền vững"]
        JOBS["JobStore<br/>job record + khóa thực thi"]
        CHECK["LangGraph checkpointer"]
        ART["ArtifactStore<br/>đầu vào + giai đoạn + cache + media"]
    end

    CLI --> REQ
    APP --> REQ
    REQ --> API --> SVC --> PIPE
    SVC <--> JOBS
    PIPE <--> CHECK
    PIPE <--> ART
    SVC <--> ART
    PIPE --> LLM
    PIPE --> TTS
    PIPE --> MEDIA
```

| Tầng | Trách nhiệm chính |
|---|---|
| Adapter yêu cầu | Chuyển file CLI, JSON metadata, upload hoặc dữ liệu ứng dụng thành `VideoJobRequest`. |
| `VideoCreator` | Facade độc lập giao thức với `submit`, `execute`, `run` và `deliver`. |
| `VideoService` | Cố định cài đặt, băm đầu vào, đăng ký job, điều phối khóa và lưu trạng thái vòng đời. |
| `VideoPipeline` | Thực thi đồ thị, kiểm tra giai đoạn, ghi receipt và trả kết quả cuối. |
| `ArtifactStore` | Ghi blob nguyên tử và cung cấp thao tác hash, liệt kê, đọc, xóa. |
| `JobStore` và checkpointer | Lưu job record, trạng thái, khóa độc quyền và tiến trình LangGraph. |
| Adapter provider/media | Cô lập API bên thứ ba, render, encode và kiểm tra file nhị phân. |

## Luồng điều khiển và dữ liệu đầu-cuối

Luồng dưới đây kết hợp vòng đời API, điều phối worker, thực thi đồ thị và giao file. Đường liền mang
điều khiển hoặc metadata; payload lớn được truyền qua kho artifact.

```mermaid
flowchart TD
    START(["Yêu cầu từ client"])
    ADAPT["Chuyển directory, upload, CLI/JSON hoặc mapping"]
    VALIDATE{"VideoJobRequest hợp lệ?"}
    REJECT["Từ chối bằng lỗi validation"]
    SUBMIT["submit(request)"]
    PREPARE["Băm byte image/music và cố định cài đặt không vận hành"]
    SPEC["Tạo JobSpec bất biến"]
    ID["Tính job_id xác định"]
    PERSIST["Ghi nguyên tử chính xác các byte đầu vào"]
    CREATE{"Job đã tồn tại?"}
    REUSE["Lấy JobRecord hiện có"]
    NEW["Tạo JobRecord ở queued"]
    REQUEUE{"Job hiện có có failed?"}
    REQ["Chuyển job về queued"]
    EXECUTE["execute(job_id)"]
    LOCK{"Lấy được khóa job không chờ?"}
    BUSY["Ném JobBusy"]
    CACHE{"Kết quả succeeded và receipt/artifact hợp lệ?"}
    RETURN["Trả VideoJobResult đã cache"]
    RUNNING["Đánh dấu running và tăng attempts"]
    GRAPH["Tiếp tục hoặc bắt đầu pipeline LangGraph"]
    CHECKPOINT["Đọc checkpoint theo job_id"]
    NEXT["Chọn node pipeline tiếp theo"]
    VALID{"Receipt và phụ thuộc trực tiếp hợp lệ?"}
    SKIP["Bỏ qua node; giữ artifact"]
    REBUILD["Vô hiệu hóa đầu ra và chạy giai đoạn"]
    STORE["Kiểm tra và lưu đầu ra"]
    RECEIPT["Ghi receipt sau tất cả đầu ra"]
    MORE{"Còn node?"}
    FINAL["Đọc và kiểm tra result.json"]
    SUCCESS["Lưu JobRecord succeeded"]
    FAIL["Lưu failed và lỗi giới hạn độ dài"]
    DELIVER{"Cần giao file?"}
    COPY["Sao chép nguyên tử MP4 và MP3"]
    RESULT(["Trả kết quả"])

    START --> ADAPT --> VALIDATE
    VALIDATE -- Không --> REJECT
    VALIDATE -- Có --> SUBMIT --> PREPARE --> SPEC --> ID --> PERSIST --> CREATE
    CREATE -- Không --> NEW --> EXECUTE
    CREATE -- Có --> REUSE --> REQUEUE
    REQUEUE -- Có --> REQ --> EXECUTE
    REQUEUE -- Không --> EXECUTE
    EXECUTE --> LOCK
    LOCK -- Không --> BUSY
    LOCK -- Có --> CACHE
    CACHE -- Có --> RETURN --> DELIVER
    CACHE -- Không --> RUNNING --> GRAPH --> CHECKPOINT --> NEXT --> VALID
    VALID -- Có --> SKIP --> MORE
    VALID -- Không --> REBUILD --> STORE --> RECEIPT --> MORE
    MORE -- Có --> NEXT
    MORE -- Không --> FINAL --> SUCCESS --> DELIVER
    REBUILD -. lỗi giai đoạn .-> FAIL
    FINAL -. lỗi validation .-> FAIL
    DELIVER -- Có --> COPY --> RESULT
    DELIVER -- Không --> RESULT
```

`run(request)` là tổ hợp đồng bộ của `submit` và `execute`. Với hàng đợi bền vững, producer nên gửi
một lần, chỉ vận chuyển job ID và để worker gọi `execute(job_id)`.

## Vòng đời yêu cầu và công việc

### Mô hình yêu cầu công khai

`VideoJobRequest` là dữ liệu Pydantic bất biến. Nó có thể chứa `VideoInput` trong bộ nhớ cho upload
web hoặc được tạo từ thư mục cục bộ bằng `VideoJobRequest.from_directory`.

```mermaid
sequenceDiagram
    participant Client
    participant Creator as VideoCreator
    participant Service as VideoService
    participant Artifacts as ArtifactStore
    participant Jobs as JobStore
    participant Pipeline as VideoPipeline

    Client->>Creator: submit(request)
    Creator->>Service: trường yêu cầu đã kiểm tra
    Service->>Service: băm đầu vào + cố định cài đặt sinh dữ liệu
    Service->>Artifacts: lưu đầu vào nguyên tử
    Service->>Jobs: create(spec.job_id, spec)
    Jobs-->>Creator: JobRecord + created
    Creator-->>Client: VideoJobSubmission

    Client->>Creator: execute(job_id)
    Creator->>Service: execute(job_id)
    Service->>Jobs: lấy khóa job không chờ
    alt đã succeeded và còn hợp lệ
        Service->>Artifacts: kiểm tra result + mọi receipt
        Service-->>Creator: kết quả cache
    else còn công việc
        Service->>Jobs: đánh dấu running, tăng attempts
        Service->>Pipeline: run(checkpointer)
        Pipeline->>Artifacts: tiếp tục giai đoạn và ghi receipt
        Pipeline-->>Service: result dictionary
        Service->>Jobs: đánh dấu succeeded + lưu result
        Service-->>Creator: result
    end
    Creator-->>Client: VideoJobResult
```

### Hành vi vòng đời

| Thao tác | Hành vi |
|---|---|
| `submit` | Kiểm tra, lưu chính xác byte upload, cố định cài đặt sinh dữ liệu, tạo hoặc tìm job xác định. |
| `execute` | Lấy khóa, trả kết quả cache đã kiểm tra hoặc tiếp tục/chạy lại pipeline. |
| `run` | Gọi `submit` rồi `execute` trong cùng process. |
| `deliver` | Gọi `execute`, sau đó công bố nguyên tử MP4 và MP3 ra filesystem. |

Job thất bại được gửi lại sẽ trở về `queued`. Worker chạy đồng thời sẽ nhận `JobBusy` thay vì tạo lặp
công việc trả phí. Kết quả thành công chỉ được dùng lại khi `result.json` và mọi receipt vẫn khớp file.

### Định danh công việc

`JobSpec.job_id` là tiền tố `vid-` cộng với 24 ký tự thập lục phân đầu tiên của SHA-256 trên JSON
chuẩn hóa:

```text
job_id = "vid-" + hex(SHA256(canonical(JobSpec)))[0:24]
```

Hash bao gồm tên/digest đầu vào, chủ đề và trường tường thuật, ngôn ngữ và giọng đọc, metadata
nguồn, lựa chọn tóm tắt, snapshot `Settings` không mang tính vận hành, revision và phiên bản
pipeline. Credential/base URL provider, cloud project/location/region, HTTP timeout, số lần retry và
độ đồng thời TTS/render bị loại khỏi hash.

Đổi `revision` để yêu cầu đầu ra mới nhưng giữ nguyên nội dung nguồn. Tăng `PIPELINE_VERSION` khi mã
hoặc prompt thay đổi đủ để các job cũ cần có định danh mới.

## Mô hình thực thể dữ liệu

Mô hình sau là bản đồ thực thể khái niệm. Class Pydantic và dataclass là kiểu runtime; các thực thể
JSON và dòng database là biểu diễn được lưu. `JobRecord` chứa JSON, không dùng khóa ngoại quan hệ.

```mermaid
classDiagram
    direction LR

    class VideoJobRequest {
      +topic
      +keywords
      +content_type
      +distribution_type
      +summary_enabled
      +language
      +voice
      +revision
      +provider overrides
    }
    class VideoInput {
      +name
      +content bytes
    }
    class JobSpec {
      +job_id computed
      +generation
      +pipeline_version
      +mọi trường yêu cầu bất biến
    }
    class InputFile {
      +name
      +sha256
    }
    class SourceMetadata {
      +author
      +email
      +website
      +final_title
      +call_to_action
      +background_music
    }
    class JobRecord {
      +job_id
      +spec JSON
      +status
      +attempts
      +error
      +result JSON
    }
    class StageReceipt {
      +fingerprint spec
      +fingerprint phụ thuộc
      +fingerprint đầu ra
    }

    VideoJobRequest "1" *-- "0..*" VideoInput : images
    VideoJobRequest "1" *-- "0..1" VideoInput : music
    VideoJobRequest "1" *-- "1" SourceMetadata
    JobSpec "1" *-- "0..*" InputFile : tham chiếu image
    JobSpec "1" *-- "0..1" InputFile : tham chiếu music
    JobSpec "1" *-- "1" SourceMetadata
    JobRecord "1" *-- "1" JobSpec : serialized spec
    JobSpec "1" --> "0..*" StageReceipt : receipt từng giai đoạn
    VideoJobRequest ..> JobSpec : chuyển đổi khi submit

    class VisionResult {
      +overall_visual_context
    }
    class ImageFact {
      +i
      +content_type
      +description
      +readable_text
      +evidence
      +concepts
      +quality
    }
    class ContentResult {
      +central_topic
      +learning_objective
      +key_messages
      +verified_facts
      +interpretations
      +missing_evidence
      +narrative_arc
      +closing_takeaway
    }
    class NarrationPlan {
      +title
      +thesis
      +language
      +final_recap
    }
    class NarrationSegment {
      +segment_id
      +purpose
      +key_idea
      +narration
      +emphasis_words
      +duration
      +source_image_index
    }
    class VisualPlan {
      +style
    }
    class VisualScene {
      +segment_id
      +visual_type
      +image_index
      +title
      +caption
      +highlight
      +motion
    }
    VisionResult "1" *-- "0..*" ImageFact
    NarrationPlan "1" *-- "1..*" NarrationSegment
    VisualPlan "1" *-- "1..*" VisualScene
    VisualScene --> NarrationSegment : cùng segment_id
    NarrationSegment --> ImageFact : chỉ mục ảnh tùy chọn
    ContentResult --> VisionResult : dựa trên
    NarrationPlan --> ContentResult : sinh từ
    VisualPlan --> NarrationPlan : xử lý hình ảnh cho

    class KeyTakeawayResult {
      +ideas
      +evidence_gaps
    }
    class KeyTakeaway {
      +rank
      +title
      +explanation
      +highlight
      +evidence
      +claim_type
    }
    class SummaryPlan {
      +enabled
      +language
    }
    class SummaryScene {
      +scene_number
      +title
      +caption
      +highlight
      +visual_prompt
      +narration
      +duration
      +takeaway_rank
      +evidence_gap
    }
    KeyTakeawayResult "1" *-- "0..3" KeyTakeaway
    SummaryPlan "1" *-- "0..4" SummaryScene
    KeyTakeawayResult --> ContentResult : đọc
    SummaryPlan --> KeyTakeawayResult : trình bày
    SummaryScene --> KeyTakeaway : ý được xếp hạng tùy chọn

    class Narration {
      +path
      +duration
    }
    class SegmentAudio {
      +segment_id
      +start
      +duration
      +emphasis_words
    }
    class SentenceClip {
      +text
      +start
      +duration
    }
    class VideoJobResult {
      +job_id
      +video
      +voiceover
      +số lượng segment
      +duration
      +av_delta_seconds
    }
    Narration "1" *-- "1..*" SegmentAudio
    SegmentAudio "1" *-- "1..*" SentenceClip
    Narration --> NarrationPlan : render từ
    VideoJobResult --> JobRecord : kết quả công khai
```

### Danh mục thực thể

| Thực thể | Nguồn / vị trí | Dạng lưu và khóa |
|---|---|---|
| `VideoJobRequest` | `video_pipeline/core_api.py` | Không lưu trực tiếp; chuyển thành `JobSpec` khi submit. |
| `VideoInput` | Upload từ API công khai | Byte gốc dưới `inputs/images/` hoặc `inputs/music/`. |
| `SourceMetadata` | Metadata yêu cầu | Nhúng trong `JobSpec.spec.source_metadata`; dùng cho credit/cảnh đóng. |
| `InputFile` | Tham chiếu file nội bộ bất biến | Tên và SHA-256 nhúng trong `JobSpec`. |
| `JobSpec` | `video_pipeline/jobs.py` | Tuần tự hóa vào job store, địa chỉ bằng job ID suy ra. |
| `JobRecord` | `storage/base.py` | Record trong store bộ nhớ, SQLite hoặc PostgreSQL. |
| `VisionResult` / `ImageFact` | Giai đoạn phân tích ảnh | `vision.json`. |
| `ContentResult` | Giai đoạn làm giàu nội dung | `content.json`. |
| `NarrationPlan` / `NarrationSegment` | Giai đoạn lời thoại | `narration_plan.json`. |
| `KeyTakeawayResult` / `KeyTakeaway` | Giai đoạn ý chính | `takeaways.json`. |
| `SummaryPlan` / `SummaryScene` | Giai đoạn tóm tắt | `summary_plan.json`. |
| `VisualPlan` / `VisualScene` | Giai đoạn kế hoạch hình ảnh | `visual_plan.json`. |
| `Narration`, `SegmentAudio`, `SentenceClip` | Timeline audio runtime | `audio/narration.json`, WAV và MP3. |
| `StageReceipt` | Schema receipt logic trong pipeline | `stages/<node>.json`. |
| Usage record | Metadata sử dụng LLM chuẩn hóa | `usage/<node>-<uuid>.json`, tổng hợp vào `usage.json`. |
| `VideoJobResult` | Kết quả công khai cuối | `result.json`, khóa artifact và đường dẫn giao file. |

## DAG các giai đoạn pipeline

Đồ thị workflow cố ý tuyến tính, nhưng các phụ thuộc dữ liệu có nhánh ở phần tóm tắt và xử lý
ảnh/media. Biểu đồ và bảng dưới đây mô tả dữ liệu logic mà node sử dụng; phụ thuộc receipt là tập con
được khai báo trong `VideoPipeline.dependency_keys`.

```mermaid
flowchart TD
    INPUTS["Đầu vào nguồn đã lưu"]
    VISION["analyze_images<br/>vision.json"]
    CONTENT["enrich_content<br/>content.json"]
    NARRATION["write_narration<br/>narration_plan.json"]
    TAKEAWAYS["extract_takeaways<br/>takeaways.json"]
    SUMMARY["generate_summary<br/>summary_plan.json"]
    VISUALS["plan_visuals<br/>visual_plan.json"]
    AUDIO["create_audio<br/>WAV + MP3 + timing"]
    RENDER["render_scenes<br/>MP4 cảnh + complete.json"]
    ASSEMBLE["assemble<br/>video.mp4 + subtitles.ass + result.json"]

    INPUTS --> VISION
    VISION --> CONTENT
    CONTENT --> NARRATION
    VISION --> NARRATION
    CONTENT --> TAKEAWAYS
    VISION --> TAKEAWAYS
    NARRATION --> TAKEAWAYS
    CONTENT --> SUMMARY
    NARRATION --> SUMMARY
    TAKEAWAYS --> SUMMARY
    NARRATION --> VISUALS
    VISION --> VISUALS
    INPUTS --> VISUALS
    NARRATION --> AUDIO
    SUMMARY --> AUDIO
    VISUALS --> RENDER
    SUMMARY --> RENDER
    AUDIO --> RENDER
    VISION --> RENDER
    INPUTS --> RENDER
    RENDER --> ASSEMBLE
    AUDIO --> ASSEMBLE
    NARRATION --> ASSEMBLE
    SUMMARY --> ASSEMBLE
    INPUTS --> ASSEMBLE
```

| # | Node LangGraph | Đầu vào trực tiếp | Marker / đầu ra chính | Trách nhiệm cốt lõi |
|---:|---|---|---|---|
| 1 | `analyze_images` | ảnh nguồn | `vision.json` | Phân tích từng ảnh độc lập, trộn theo chỉ mục nguồn, phân loại ảnh và ghi bằng chứng thấy được. |
| 2 | `enrich_content` | `vision.json` | `content.json` | Phân biệt fact đã xác nhận, diễn giải, khoảng trống bằng chứng và hướng tường thuật. |
| 3 | `write_narration` | content và vision | `narration_plan.json` | Tạo kịch bản biên tập theo thứ tự và gắn chi tiết theo từng ảnh. |
| 4 | `extract_takeaways` | content, vision, narration | `takeaways.json` | Xếp hạng tối đa ba ý có bằng chứng và ghi rõ khoảng trống. |
| 5 | `generate_summary` | content, narration, takeaways | `summary_plan.json` | Tạo 0 cảnh khi tắt, hoặc đúng bốn cảnh tóm tắt bản địa hóa khi bật. |
| 6 | `plan_visuals` | narration, vision, ảnh nguồn | `visual_plan.json` | Gán hình ảnh hoặc text card cho từng đoạn biên tập. |
| 7 | `create_audio` | narration biên tập, summary | `audio/narration.json`, WAV, MP3 | Trộn lời thoại, tổng hợp/cache câu, kiểm tra ngôn ngữ và tạo timeline chính xác. |
| 8 | `render_scenes` | visual plan, summary, timing, phân loại vision, ảnh nguồn | `render/complete.json`, MP4 cảnh | Render cảnh biên tập và tóm tắt, sau đó cảnh đóng do renderer sở hữu. |
| 9 | `assemble` | cảnh, audio, music tùy chọn, plan biên tập/summary để đếm | `result.json`, MP4, ASS, usage | Đốt phụ đề, mix/master audio, encode, kiểm tra `ffprobe` và ghi metadata. |

> **Lưu ý toàn vẹn hiện tại:** `write_narration` đọc cả `content.json` và `vision.json`, nhưng receipt
> chỉ khai báo `content.json`. `render_scenes` đọc phân loại vision và ảnh nguồn, nhưng receipt chỉ
> khai báo visual plan, summary plan và narration timing. Các thiếu sót này thường được che bởi
> invalidation từ các giai đoạn phía trước, nhưng vẫn là khoảng trống nếu chạy lại upstream tạo đầu ra
> đã khai báo giống hệt byte trong khi giá trị dùng trực tiếp lại đổi. Ví dụ, phân loại vision thay
> đổi có thể tác động cách fit ảnh dù JSON visual plan vẫn giống hệt. `assemble` cũng đọc plan biên
> tập/summary để đếm kết quả, nhưng các giá trị này thường truyền qua audio/render dependency đã khai
> báo.

`PromptRunner` cho phép tối đa một prompt sửa lỗi lần thứ hai sau phản hồi có cấu trúc bị từ chối.
Adapter provider tự retry lỗi tạm thời. Usage được ghi sau mọi lời gọi đã tính phí, kể cả khi phản
hồi không đúng cấu trúc.

### Bất biến của nhánh tóm tắt

Tóm tắt không được chèn trực tiếp vào `NarrationPlan` hay `VisualPlan` biên tập đã lưu. Khi dựng âm
thanh và render:

1. ID đoạn biên tập được giữ nguyên;
2. ID cảnh tóm tắt nối tiếp sau ID biên tập cuối;
3. hình ảnh tóm tắt được tạo thành text card;
4. quy tắc một-ảnh-một-cảnh chỉ áp dụng cho đoạn biên tập dùng ảnh nguồn; và
5. cảnh đóng vẫn thuộc renderer.

Nếu cảnh tóm tắt vượt thời lượng theo distribution, pipeline có thể sửa riêng phần tóm tắt đúng một
lần, ghi lại `summary_plan.json`, cập nhật receipt và thử tạo audio lần nữa. Xung đột còn lại sẽ bị
thất bại rõ ràng.

## Luồng media và mốc thời gian

```mermaid
flowchart LR
    EDIT["NarrationPlan biên tập"] --> MERGE["Trộn với SummaryPlan"]
    SUMMARY["SummaryPlan"] --> MERGE
    MERGE --> LANG["Kiểm tra ngôn ngữ và số đọc"]
    LANG --> SPLIT["Tách câu và loại trùng"]
    SPLIT --> TTS["CachingTTS + TTSProvider<br/>đồng thời giới hạn"]
    TTS --> CACHE["Cache WAV theo nội dung"]
    TTS --> TIMELINE["Timeline toàn cục theo sample"]
    TIMELINE --> WAV["WAV hoàn chỉnh"]
    WAV --> MP3["MP3 voiceover"]
    TIMELINE --> SUB["Sự kiện phụ đề ASS"]
    TIMELINE --> SCHEDULE["Lịch cảnh theo frame"]
    VISUAL["VisualPlan biên tập + text card tóm tắt"] --> RENDER["Render cảnh đồng thời"]
    IMAGES["Ảnh nguồn đã chuẩn hóa"] --> RENDER
    SCHEDULE --> RENDER
    RENDER --> CLOSE["Cảnh đóng"]
    CLOSE --> CONCAT["Nối clip cảnh"]
    SUB --> BURN["Đốt phụ đề"]
    WAV --> MIX["Mix voice / music tùy chọn"]
    MUSIC["Nhạc nền tùy chọn"] --> MIX
    CONCAT --> BURN --> MIX --> ENCODE["Encode H.264 / AAC + faststart"]
    ENCODE --> PROBE["ffprobe kiểm tra thời lượng và stream"]
    PROBE --> VIDEO["MP4 cuối"]
```

`NarrationBuilder` loại câu trùng, tổng hợp phần văn bản duy nhất với độ đồng thời giới hạn, chèn
khoảng nghỉ và đuôi cảnh, áp thời lượng tối thiểu cho mở đầu và cảnh đã lập kế hoạch, rồi thêm khoảng
im lặng cho cảnh đóng. Ranh giới cảnh dùng timestamp audio cộng dồn; số frame được tính từ thời điểm
cuối đã làm tròn để không tích lũy sai lệch giữa các cảnh.

Giai đoạn lắp ghép:

1. nối các clip cảnh;
2. đốt phụ đề ASS theo mốc thời gian câu;
3. chuẩn hóa loudness cho lời thoại;
4. tùy chọn lặp, cắt, fade và side-chain-duck nhạc;
5. encode H.264/AAC với `faststart`; và
6. đối chiếu thời lượng và stream media cuối với timeline lời thoại.

## Cấu trúc artifact và trạng thái

Artifact được đặt trong namespace theo job ID xác định:

```text
jobs/<job_id>/
  inputs/
    images/<tên gốc>
    music/<tên gốc>
  vision.json
  content.json
  narration_plan.json
  takeaways.json
  summary_plan.json
  visual_plan.json
  audio/
    narration.json
    narration_full.wav
    narration_full.mp3
  render/
    visual_001.mp4
    ...
    closing.json
    complete.json
  stages/
    analyze_images.json
    ...
    assemble.json
  usage/
    <node>-<uuid>.json
  usage.json
  subtitles.ass
  video.mp4
  result.json

cache/tts/<sha256>.wav
```

### Receipt giai đoạn

Mỗi `stages/<node>.json` chứa:

```json
{
  "spec": "<sha256 của JobSpec JSON>",
  "dependencies": {
    "jobs/<job_id>/<dependency-key>": "<sha256>"
  },
  "outputs": {
    "jobs/<job_id>/<output-key>": "<sha256>"
  }
}
```

Receipt chỉ khớp khi:

- fingerprint spec không đổi;
- tập khóa phụ thuộc và hash khớp chính xác;
- tập khóa đầu ra đúng với định nghĩa node;
- mọi đầu ra tồn tại; và
- mọi hash đầu ra khớp receipt.

Điều này mạnh hơn việc chỉ kiểm tra file marker của giai đoạn. `render/closing.json` là metadata
timestamp phụ trợ để tái sử dụng cách trình bày cảnh đóng; file này không nằm trong tập đầu ra được
khai báo cho receipt `render_scenes`.

### Thực thể job-store

`JobRecord` logic có các trường:

| Trường | Ý nghĩa |
|---|---|
| `job_id` | Khóa chính xác định. |
| `spec` | `JobSpec` tuần tự hóa thành JSON/JSONB. |
| `status` | `queued`, `running`, `succeeded` hoặc `failed`. |
| `attempts` | Số lần thực thi đã vào trạng thái running. |
| `error` | Tên/Thông báo exception giới hạn độ dài từ lần lỗi gần nhất. |
| `result` | Dictionary kết quả công khai thành công gần nhất. |
| `created_at` / `updated_at` | Timestamp backend bền vững; không thuộc dataclass bộ nhớ. |

Các bảng checkpoint LangGraph do checkpointer quản lý và tách khỏi bảng ứng dụng này.

## Lưu trữ và phục hồi

Hệ thống có hai vai trò lưu trữ:

| Vai trò | Dữ liệu | Triển khai hiện tại |
|---|---|---|
| Kho artifact | Đầu vào, JSON giai đoạn, receipt, usage, cache TTS, clip cảnh, audio, phụ đề, video cuối | `LocalArtifactStore` dưới `ARTIFACT_DIR` |
| Trạng thái job và checkpoint | Job record, attempts, khóa, result, tiến trình LangGraph | Memory, SQLite hoặc PostgreSQL |

`STORAGE_BACKEND` chỉ đổi job/checkpoint persistence, không đổi artifact persistence. Vì vậy worker
phân tán dùng PostgreSQL vẫn phải chia sẻ cùng `ARTIFACT_DIR` có quyền ghi.

### Thuật toán phục hồi

Mỗi node pipeline áp dụng các quy tắc sau:

```mermaid
flowchart TD
    NODE["Vào node"] --> RECEIPT{"Receipt khớp?"}
    RECEIPT -- Có --> ANALYZE{"Là node analyze_images?"}
    ANALYZE -- Không --> SKIP["Bỏ qua node"]
    ANALYZE -- Có --> INPUT{"Hash đầu vào đã lưu khớp JobSpec?"}
    INPUT -- Có --> SKIP
    INPUT -- Không --> INVALID
    RECEIPT -- Không --> STALE{"Đã có receipt hoặc marker?"}
    STALE -- Có --> INVALID["Xóa đầu ra node và receipt"]
    STALE -- Không --> RUN["Chạy node"]
    INVALID --> RUN
    RUN --> VALIDATE{"Schema/output/media hợp lệ?"}
    VALIDATE -- Không --> FAILED["Để node thất bại"]
    VALIDATE -- Có --> WRITE["Ghi receipt cuối cùng"]
    WRITE --> NEXT["Tăng checkpoint sang node tiếp theo"]
    SKIP --> NEXT
```

Checkpoint và receipt giải quyết hai loại lỗi khác nhau:

- checkpoint nhớ node kế tiếp sau một chuyển tiếp graph thành công;
- receipt chứng minh node đã hoàn thành vẫn khớp spec, đầu vào và đầu ra;
- cache TTS theo câu tránh tổng hợp lại phần đã hoàn thành trong stage bị lỗi; và
- file cảnh tồn tại tránh render lại clip đã hoàn thành trong stage render bị lỗi.

Nếu checkpoint lỗi thời hoặc đã hoàn tất nhưng artifact không hợp lệ, pipeline xóa checkpoint thread
và bắt đầu lại việc duyệt graph. Artifact hợp lệ vẫn được bỏ qua dựa trên receipt.

Byte nguồn đã lưu bị hỏng hoặc thiếu không được pipeline sinh lại. Stage `analyze_images` đối chiếu
chúng với hash trong `JobSpec` và báo lỗi khi không khớp; gửi lại cùng request sẽ khôi phục đúng byte
trước khi tạo hoặc dùng lại job.

### Hành vi backend

| Backend | Job record và checkpoint | Khóa theo job | Mục đích |
|---|---|---|---|
| `memory` | Record process-local và `InMemorySaver` | Tập khóa thread-safe trong process | Test và chạy một process tạm thời |
| `sqlite` | File SQLite chính và database LangGraph riêng | `BEGIN IMMEDIATE` trong database khóa theo job | Dùng local bền vững hoặc một host |
| `postgres` | `video_jobs` và bảng LangGraph PostgreSQL | `pg_try_advisory_lock` theo session | Triển khai nhiều worker bền vững |

Kiểm tra khóa SQLite và PostgreSQL không chờ. Khóa session PostgreSQL được giải phóng khi worker đóng
kết nối, tránh khóa ứng dụng bị kẹt.

## Ranh giới provider và render

### Hợp đồng AI

`LLMProvider` cung cấp generation bị ràng buộc schema và usage chuẩn hóa. `TTSProvider` trả byte WAV
PCM. `PromptRunner` áp dụng validation và sửa lỗi ở tầng ứng dụng trước khi nhận artifact.

Provider được cố định theo job:

- ngôn ngữ và thị giác: Google, OpenAI, Anthropic hoặc OpenRouter;
- giọng nói: Google, OpenAI hoặc OpenRouter;
- override ở request ưu tiên hơn mặc định môi trường cho job Python/API;
- metadata CLI và cờ CLI được chuyển thành cùng các trường override của request.

`CachingTTS` lập khóa clip giọng nói theo định danh provider, model, chính xác văn bản tổng hợp,
locale, giọng đã resolve và style. Cache nằm ngoài namespace job vì cùng giọng đọc có thể dùng lại giữa các
job.

### Hợp đồng media

- `ImageLibrary` áp EXIF rotation, chuẩn hóa và thứ tự manifest.
- `FrameComposer` và `SceneRenderer` áp chiến lược fit theo loại nội dung và safe area.
- `FFmpeg` sở hữu việc chạy cảnh đồng thời giới hạn và gọi lệnh nhị phân.
- `AssSubtitleWriter` dùng chính xác timeline `SentenceClip` và từ nhấn của segment.
- `VideoAssembler` nối cảnh, gắn phụ đề, mix và encode media.
- `ffprobe` kiểm tra sự hiện diện của stream audio/video và thời lượng container; chênh lệch thời
  lượng cuối được đo so với timeline lời thoại.

## Mô hình triển khai

Với hàng đợi bền vững, tách submission và execution. Producer lưu yêu cầu và đưa duy nhất `job_id`
vào queue. Worker mở cùng state backend và artifact mount, sau đó gọi `execute(job_id)`.

Mỗi worker cần cùng:

- package Python và cài đặt sinh dữ liệu đã cố định tương thích;
- credential provider và model đã chọn;
- `DATABASE_URL` hoặc cấu hình state SQLite;
- `ARTIFACT_DIR` chia sẻ, có quyền ghi;
- FFmpeg, `ffprobe`, libass và font cho ngôn ngữ được chọn.

Topo triển khai là:

```mermaid
flowchart LR
    CLIENT["Producer API / orchestrator"] --> QUEUE["Queue ngoài hoặc orchestrator"]
    CLIENT --> API["Creator submit"]
    API --> STORE["PostgreSQL chia sẻ<br/>job record + checkpoint"]
    API --> FS["Artifact mount chia sẻ"]
    QUEUE --> W1["Worker 1<br/>execute(job_id)"]
    QUEUE --> W2["Worker 2<br/>execute(job_id)"]
    W1 --> STORE
    W2 --> STORE
    W1 --> FS
    W2 --> FS
    W1 --> PROVIDERS["Provider LLM / TTS"]
    W2 --> PROVIDERS
```

Không dùng backend memory giữa nhiều process. Không đặt byte ảnh hoặc media sinh ra trong metadata
queue. PostgreSQL điều phối worker và checkpoint; artifact mount chia sẻ mang toàn bộ dữ liệu lớn.

## Bản đồ mã nguồn

| Vùng | Module chính |
|---|---|
| Facade package công khai | `leo_video_creator/__init__.py`, `video_pipeline/__init__.py` |
| Adapter CLI và JSON | `video_pipeline/cli.py`, `main.py`, `create-video.sh` |
| Facade request và lifecycle công khai | `video_pipeline/core_api.py` |
| Thực thể job và định danh xác định | `video_pipeline/jobs.py` |
| Composition root | `video_pipeline/runtime.py` |
| Vòng đời job, khóa và kiểm tra kết quả | `video_pipeline/service.py`, `storage/` |
| Workflow, phụ thuộc và receipt | `video_pipeline/pipeline.py` |
| Schema kết quả sinh có cấu trúc | `video_pipeline/models.py` |
| Prompt task và chiến lược validation | `video_pipeline/prompts.py` |
| Provider, retry và cache TTS | `video_pipeline/ai/` |
| Kiểm tra ngôn ngữ đọc, PCM audio và timing | `video_pipeline/text.py`, `video_pipeline/audio.py` |
| Ảnh, typography và render cảnh | `video_pipeline/visuals.py` |
| Phụ đề ASS và lắp ghép cuối | `video_pipeline/subtitles.py`, `video_pipeline/assembler.py` |
| Thực thi FFmpeg và kiểm tra media | `video_pipeline/media.py` |
| Giao file cuối nguyên tử | `video_pipeline/delivery.py` |

Xem [Developer Notes](developer-notes.md) cho ví dụ request và tích hợp adapter. Xem [Content
Types tiếng Việt](content-types-vi.md) cho hành vi chiến lược nội dung và các trường request.
