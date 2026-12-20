# Kiến trúc hệ thống

![Luồng kiến trúc LEO Video Creator](architecture_flow.png)

[Quay lại README](../README.md) · [English version](architecture.md)

LEO Video Creator tạo video theo quy trình **lấy lời thoại làm trung tâm**: nội dung được kiểm tra và
chuyển thành lời thoại trước, rồi mới dựng hình ảnh để minh họa. Mỗi yêu cầu hợp lệ trở thành một
`JobSpec` bất biến. Nếu hai yêu cầu giống hệt nhau, hệ thống sẽ tạo cùng một `job_id`.

Quy trình lưu các tệp trung gian và đầu ra (artifact), kiểm tra chúng trước khi dùng lại, và có thể
tiếp tục từ phần đã hoàn tất nếu một giai đoạn hoặc tiến trình xử lý (worker) gặp lỗi. Tài liệu này giải thích cách các
thành phần trong `leo_video_pipeline/` và `storage/` phối hợp: từ lúc nhận yêu cầu, tạo video, lưu dữ
liệu, cho đến khi phục hồi và giao tệp đầu ra.

## Mục lục

- [Các nguyên tắc kiến trúc](#các-nguyên-tắc-kiến-trúc)
- [Ngữ cảnh hệ thống](#ngữ-cảnh-hệ-thống)
- [Luồng xử lý từ đầu đến cuối](#luồng-xử-lý-từ-đầu-đến-cuối)
- [Vòng đời yêu cầu và công việc](#vòng-đời-yêu-cầu-và-công-việc)
- [Mô hình dữ liệu](#mô-hình-dữ-liệu)
- [Các giai đoạn trong quy trình xử lý](#các-giai-đoạn-trong-quy-trình-xử-lý)
- [Tạo âm thanh, hình ảnh và đồng bộ thời gian](#tạo-âm-thanh-hình-ảnh-và-đồng-bộ-thời-gian)
- [Cấu trúc tệp và trạng thái](#cấu-trúc-tệp-và-trạng-thái)
- [Lưu trữ và tiếp tục sau sự cố](#lưu-trữ-và-tiếp-tục-sau-sự-cố)
- [Ranh giới giữa AI và xử lý media](#ranh-giới-giữa-ai-và-xử-lý-media)
- [Mô hình triển khai](#mô-hình-triển-khai)
- [Bản đồ mã nguồn](#bản-đồ-mã-nguồn)

## Các nguyên tắc kiến trúc

### 1. Lời thoại dẫn dắt phần hình ảnh

Hệ thống phân tích tài liệu nguồn, xây dựng nội dung rồi kiểm tra lời thoại trước khi lên ý tưởng hình
ảnh. Mỗi cảnh được thiết kế để minh họa cho một đoạn lời thoại cụ thể:

```text
tài liệu nguồn -> nội dung -> lời thoại -> kế hoạch hình ảnh -> chuyển văn bản thành giọng nói -> cảnh video
```

Cách làm này giúp lời thoại, phụ đề, tiêu đề, từ ngữ cần nhấn và ảnh nguồn luôn thống nhất với nhau.

### 2. Kiểm tra dữ liệu ở từng giai đoạn

AI tạo nội dung theo cấu trúc yêu cầu, nhưng dữ liệu chỉ được chuyển sang giai đoạn tiếp theo sau khi
được kiểm tra bằng schema Pydantic và các quy tắc của ứng dụng. Hệ thống xác minh cả phản hồi của nhà
cung cấp AI, ảnh được tham chiếu, ngôn ngữ lời thoại, cách ghép ảnh với cảnh, số cảnh tóm tắt và giới
hạn thời lượng.

### 3. Tệp trung gian giúp tiếp tục công việc

Các tệp JSON, âm thanh, clip cảnh và video cuối được lưu trong kho artifact. LangGraph chỉ theo dõi
`job_id` và các giai đoạn đã hoàn tất; dữ liệu lớn không nằm trong trạng thái của LangGraph. Mỗi giai
đoạn có một bản ghi kiểm tra (`receipt`) gồm mã băm của `JobSpec`, các đầu vào trực tiếp và các tệp
đầu ra. Nhờ vậy, hệ thống biết phần nào còn hợp lệ để dùng lại.

### 4. Yêu cầu giống nhau dùng chung một định danh

Hai yêu cầu giống hệt nhau sẽ có cùng `job_id`. Hệ thống tạo mã này từ nội dung `JobSpec` đã chuẩn
hóa, bao gồm tên và mã SHA-256 của tệp đầu vào, các trường yêu cầu, thông tin nguồn, cài đặt ảnh hưởng
đến video, `revision` và `PIPELINE_VERSION`.

Thông tin bí mật và cài đặt chỉ phục vụ vận hành không tham gia tạo mã. Ví dụ: thông tin đăng nhập,
địa chỉ dịch vụ, mã dự án và khu vực trên nền tảng đám mây, thời gian chờ HTTP, số lần thử lại, hay
giới hạn số tác vụ TTS/dựng video chạy cùng lúc.

### 5. Nội dung tóm tắt là một nhánh riêng

Phần tóm tắt được tạo riêng, không làm thay đổi các đoạn lời thoại biên tập hay quy tắc mỗi ảnh nguồn
ứng với một cảnh. Hệ thống rút ra các ý chính từ toàn bộ tài liệu, lưu vào `SummaryPlan`, rồi mới ghép
phần này vào lời thoại và hình ảnh khi tạo video.

```text
mở đầu + nội dung chi tiết + 0 hoặc 2 cảnh tóm tắt + cảnh kết do hệ thống dựng
```

### 6. Có thể thay nhà cung cấp mà không đổi quy trình

Google, OpenAI, Anthropic và OpenRouter đều được kết nối qua cùng một giao diện, nên có thể thay đổi
nhà cung cấp mà không phải viết lại quy trình. Pillow bố trí hình ảnh; FFmpeg xử lý âm thanh/video;
`ffprobe` kiểm tra tệp video cuối.

## Ngữ cảnh hệ thống

Các ứng dụng tích hợp—CLI, chương trình Python, FastAPI, Dagster hoặc Airflow—đều gửi yêu cầu qua
package công khai `leo_video_creator`. Chúng không gọi trực tiếp nhà cung cấp AI hay FFmpeg.

```mermaid
flowchart LR
    CLI["CLI / shell / tệp JSON"]
    APP["Python / FastAPI / Dagster / Airflow"]
    REQ["VideoJobRequest<br/>yêu cầu bất biến"]
    API["VideoCreator<br/>gửi / chạy / giao kết quả"]
    SVC["VideoService<br/>định danh / khóa / vòng đời"]
    PIPE["VideoPipeline<br/>các bước xử lý LangGraph"]

    subgraph External["Hệ thống bên ngoài"]
        LLM["Nhà cung cấp AI / phân tích ảnh"]
        TTS["Nhà cung cấp giọng nói"]
        MEDIA["Pillow / phông chữ / FFmpeg / ffprobe"]
    end

    subgraph Durable["Nơi lưu dữ liệu bền vững"]
        JOBS["JobStore<br/>thông tin công việc + khóa chạy"]
        CHECK["LangGraph checkpointer<br/>điểm tiếp tục"]
        ART["ArtifactStore<br/>đầu vào + tệp trung gian + cache + media"]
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

| Thành phần | Nhiệm vụ |
|---|---|
| Bộ chuyển đổi yêu cầu | Chuyển tệp, JSON, nội dung tải lên hoặc dữ liệu ứng dụng thành `VideoJobRequest`. |
| `VideoCreator` | Cung cấp các thao tác `submit`, `execute`, `run` và `deliver` cho mọi kiểu ứng dụng. |
| `VideoService` | Tạo định danh, lưu đầu vào, đăng ký công việc, quản lý khóa và cập nhật trạng thái. |
| `VideoPipeline` | Chạy các giai đoạn, kiểm tra tệp đầu ra và trả kết quả video. |
| `ArtifactStore` | Lưu tệp đầy đủ một cách an toàn; hỗ trợ băm, đọc, liệt kê và xóa. |
| `JobStore` và checkpointer | Lưu thông tin/trạng thái công việc, khóa chạy và tiến độ LangGraph. |
| Bộ chuyển đổi AI/media | Kết nối API bên ngoài, dựng cảnh, mã hóa và kiểm tra tệp media. |

## Luồng xử lý từ đầu đến cuối

Sơ đồ dưới đây cho thấy hành trình của một yêu cầu: từ lúc ứng dụng gửi yêu cầu, worker xử lý công
việc, đến khi video được giao. Các đường nối thể hiện luồng xử lý; những tệp lớn được lưu trong kho
artifact thay vì truyền qua hàng đợi.

```mermaid
flowchart TD
    START(["Ứng dụng gửi yêu cầu"])
    ADAPT["Chuyển dữ liệu từ tệp, CLI, JSON hoặc ứng dụng"]
    VALIDATE{"VideoJobRequest hợp lệ?"}
    REJECT["Trả lỗi kiểm tra dữ liệu"]
    SUBMIT["submit(request)"]
    PREPARE["Băm ảnh/nhạc và cố định cài đặt tạo video"]
    SPEC["Tạo JobSpec bất biến"]
    ID["Tạo job_id"]
    PERSIST["Lưu nguyên vẹn các tệp đầu vào"]
    CREATE{"Công việc đã tồn tại?"}
    REUSE["Dùng JobRecord hiện có"]
    NEW["Tạo JobRecord ở trạng thái queued"]
    REQUEUE{"Công việc trước đó bị lỗi?"}
    REQ["Đưa công việc về queued"]
    EXECUTE["execute(job_id)"]
    LOCK{"Lấy được khóa chạy?"}
    BUSY["Báo JobBusy"]
    CACHE{"Kết quả và các tệp đã lưu còn hợp lệ?"}
    RETURN["Trả VideoJobResult đã lưu"]
    RUNNING["Đánh dấu running và tăng số lần chạy"]
    GRAPH["Bắt đầu hoặc tiếp tục quy trình LangGraph"]
    CHECKPOINT["Đọc điểm tiếp tục theo job_id"]
    NEXT["Chuyển sang giai đoạn kế tiếp"]
    VALID{"Bản ghi kiểm tra và đầu vào còn hợp lệ?"}
    SKIP["Bỏ qua; dùng lại kết quả"]
    REBUILD["Xóa kết quả cũ và chạy lại giai đoạn"]
    STORE["Kiểm tra rồi lưu tệp đầu ra"]
    RECEIPT["Ghi bản kiểm tra sau cùng"]
    MORE{"Còn giai đoạn nào?"}
    FINAL["Đọc và kiểm tra result.json"]
    SUCCESS["Lưu JobRecord ở trạng thái succeeded"]
    FAIL["Lưu trạng thái lỗi và thông báo"]
    DELIVER{"Có yêu cầu chép tệp ra ngoài?"}
    COPY["Chép MP4 và MP3 nguyên tử"]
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

`run(request)` lần lượt gọi `submit` rồi `execute` trong cùng một tiến trình. Khi dùng hàng đợi, ứng
dụng gửi yêu cầu để lưu công việc, sau đó chỉ cần đưa `job_id` vào hàng đợi. Worker nhận ID và gọi
`execute(job_id)` để xử lý.

## Vòng đời yêu cầu và công việc

### Mô hình yêu cầu công khai

`VideoJobRequest` là đối tượng Pydantic bất biến. Ứng dụng web có thể gửi ảnh/nhạc dưới dạng
`VideoInput`; chương trình chạy trên máy có thể tạo yêu cầu từ thư mục bằng
`VideoJobRequest.from_directory`.

```mermaid
sequenceDiagram
    participant Client as Ứng dụng
    participant Creator as VideoCreator
    participant Service as VideoService
    participant Artifacts as ArtifactStore
    participant Jobs as JobStore
    participant Pipeline as VideoPipeline

    Client->>Creator: submit(request)
    Creator->>Service: các trường yêu cầu đã kiểm tra
    Service->>Service: băm đầu vào + cố định cài đặt tạo video
    Service->>Artifacts: lưu đầu vào nguyên tử
    Service->>Jobs: create(spec.job_id, spec)
    Jobs-->>Creator: JobRecord + cờ created
    Creator-->>Client: VideoJobSubmission

    Client->>Creator: execute(job_id)
    Creator->>Service: execute(job_id)
    Service->>Jobs: lấy khóa công việc, không chờ
    alt đã thành công và dữ liệu còn hợp lệ
        Service->>Artifacts: kiểm tra kết quả và từng bản ghi kiểm tra
        Service-->>Creator: kết quả đã lưu
    else vẫn còn việc cần làm
        Service->>Jobs: đánh dấu running, tăng số lần chạy
        Service->>Pipeline: run(checkpointer)
        Pipeline->>Artifacts: tiếp tục giai đoạn và ghi bản kiểm tra
        Pipeline-->>Service: dữ liệu kết quả
        Service->>Jobs: đánh dấu succeeded + lưu kết quả
        Service-->>Creator: kết quả
    end
    Creator-->>Client: VideoJobResult
```

### Hành vi vòng đời

| Thao tác | Chức năng |
|---|---|
| `submit` | Kiểm tra yêu cầu, lưu nguyên vẹn tệp tải lên, cố định cài đặt tạo video rồi tạo mới hoặc tìm công việc tương ứng. |
| `execute` | Lấy khóa chạy, trả kết quả đã kiểm tra hoặc tiếp tục/chạy lại các giai đoạn còn thiếu. |
| `run` | Gọi `submit` rồi `execute` trong cùng tiến trình. |
| `deliver` | Chạy công việc rồi chép MP4 và MP3 ra đường dẫn yêu cầu một cách an toàn. |

Nếu gửi lại yêu cầu của một công việc đã lỗi, hệ thống đưa công việc về `queued` để chạy lại. Nếu một
worker khác đang xử lý cùng công việc, lời gọi mới sẽ nhận `JobBusy`; hệ thống không khởi chạy lần
thứ hai song song. Kết quả thành công chỉ được dùng lại khi `result.json` và mọi bản ghi kiểm tra
đều khớp với các tệp hiện có.

### Định danh công việc

`JobSpec.job_id` gồm tiền tố `vid-` và 24 ký tự đầu của mã SHA-256 tính trên JSON chuẩn hóa:

```text
job_id = "vid-" + hex(SHA256(canonical(JobSpec)))[0:24]
```

Mã này được tính từ tên và mã băm của tệp đầu vào, chủ đề, nội dung yêu cầu, ngôn ngữ, giọng đọc,
thông tin nguồn, lựa chọn tóm tắt, các cài đặt ảnh hưởng đến video, `revision` và phiên bản quy trình.
Thông tin đăng nhập, địa chỉ dịch vụ, mã dự án/khu vực trên nền tảng đám mây, thời gian chờ HTTP, số
lần thử lại và giới hạn chạy đồng thời của TTS/dựng video không ảnh hưởng đến mã này.

Đổi `revision` nếu muốn tạo video mới từ cùng đầu vào. Cấu hình `PIPELINE_VERSION` trong môi trường
hoặc `.env` (theo mặc định mẫu trong `.env.example`) khi thay đổi mã hoặc chỉ dẫn cho AI khiến kết quả
cũ không còn phù hợp để dùng lại.

## Mô hình dữ liệu

Sơ đồ sau cho thấy các đối tượng dữ liệu liên hệ với nhau như thế nào. Các lớp Pydantic và dataclass
là kiểu dữ liệu dùng khi chương trình chạy; dữ liệu lưu trên đĩa hoặc trong cơ sở dữ liệu là các bản
JSON hay record tương ứng. `JobRecord` lưu `JobSpec` dưới dạng JSON, không tạo khóa ngoại cho từng
trường.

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
      +ghi đè nhà cung cấp
    }
    class VideoInput {
      +name
      +content (byte dữ liệu)
    }
    class JobSpec {
      +job_id (được tính từ nội dung)
      +generation (cài đặt tạo video)
      +pipeline_version
      +các trường yêu cầu bất biến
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
      +mã băm spec
      +mã băm các tệp phụ thuộc
      +mã băm các tệp đầu ra
    }

    VideoJobRequest "1" *-- "0..*" VideoInput : ảnh
    VideoJobRequest "1" *-- "0..1" VideoInput : nhạc
    VideoJobRequest "1" *-- "1" SourceMetadata : thông tin nguồn
    JobSpec "1" *-- "0..*" InputFile : thông tin ảnh
    JobSpec "1" *-- "0..1" InputFile : thông tin nhạc
    JobSpec "1" *-- "1" SourceMetadata : thông tin nguồn
    JobRecord "1" *-- "1" JobSpec : đặc tả dạng JSON
    JobSpec "1" --> "0..*" StageReceipt : bản kiểm tra từng giai đoạn
    VideoJobRequest ..> JobSpec : chuyển thành khi submit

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
    NarrationSegment --> ImageFact : tham chiếu ảnh nếu có
    ContentResult --> VisionResult : sử dụng kết quả phân tích ảnh
    NarrationPlan --> ContentResult : tạo lời thoại từ
    VisualPlan --> NarrationPlan : minh họa cho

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
      +evidence_note
    }
    KeyTakeawayResult "1" *-- "0..3" KeyTakeaway
    SummaryPlan "1" *-- "0..2" SummaryScene
    KeyTakeawayResult --> ContentResult : rút ý từ
    SummaryPlan --> KeyTakeawayResult : trình bày
    SummaryScene --> KeyTakeaway : có thể gắn với một ý chính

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
    Narration --> NarrationPlan : tạo từ
    VideoJobResult --> JobRecord : kết quả trả về ứng dụng
```

### Danh mục thực thể

| Đối tượng | Nguồn / vị trí | Cách lưu |
|---|---|---|
| `VideoJobRequest` | `leo_video_pipeline/core_api.py` | Không lưu trực tiếp; khi gửi yêu cầu, đối tượng này được chuyển thành `JobSpec`. |
| `VideoInput` | Tệp tải lên qua API | Byte gốc được lưu dưới `inputs/images/` hoặc `inputs/music/`. |
| `SourceMetadata` | Thông tin nguồn trong yêu cầu | Nằm trong `JobSpec.spec.source_metadata`; dùng cho phần ghi công và cảnh kết. |
| `InputFile` | Tham chiếu bất biến đến tệp | Tên và mã SHA-256 nằm trong `JobSpec`. |
| `JobSpec` | `leo_video_pipeline/jobs.py` | Lưu trong kho trạng thái công việc; `job_id` được tính từ nội dung của nó. |
| `JobRecord` | `storage/base.py` | Lưu trong bộ nhớ, SQLite hoặc PostgreSQL. |
| `VisionResult` / `ImageFact` | Giai đoạn phân tích ảnh | `vision.json`. |
| `ContentResult` | Giai đoạn xây dựng và xác minh nội dung | `content.json`, `verified_content.json`. |
| `NarrationPlan` / `NarrationSegment` | Giai đoạn viết lời thoại | `narration_plan.json`. |
| `KeyTakeawayResult` / `KeyTakeaway` | Giai đoạn rút ý chính | `takeaways.json`. |
| `SummaryPlan` / `SummaryScene` | Giai đoạn tạo phần tóm tắt | `summary_plan.json`. |
| `VisualPlan` / `VisualScene` | Giai đoạn lập kế hoạch hình ảnh | `visual_plan.json`. |
| `Narration`, `SegmentAudio`, `SentenceClip` | Dòng thời gian âm thanh | `audio/narration.json`, WAV và MP3. |
| `StageReceipt` | Bản ghi kiểm tra của một giai đoạn | `stages/<node>.json`. |
| Bản ghi mức sử dụng | Thông tin sử dụng mô hình ngôn ngữ đã chuẩn hóa | `usage/<node>-<uuid>.json`, sau đó gộp vào `usage.json`. |
| `VideoJobResult` | Kết quả cuối trả cho ứng dụng | `result.json`, khóa tệp artifact và đường dẫn giao tệp. |

## Các giai đoạn trong quy trình xử lý

Các giai đoạn chạy theo thứ tự, nhưng dữ liệu có một số nhánh: phần tóm tắt được tạo riêng, còn ảnh
nguồn được dùng ở cả bước phân tích lẫn dựng cảnh. Sơ đồ và bảng dưới đây liệt kê những dữ liệu mỗi
giai đoạn thực sự đọc. Bản ghi kiểm tra có thể chỉ theo dõi một phần các phụ thuộc này; chi tiết được
nêu trong ghi chú bên dưới.

```mermaid
flowchart TD
    INPUTS["Đầu vào nguồn đã lưu"]
    VISION["analyze_images<br/>vision.json"]
    CONTENT["enrich_content<br/>content.json"]
    VERIFIED["verify_content<br/>verified_content.json"]
    NARRATION["write_narration<br/>narration_plan.json"]
    TAKEAWAYS["extract_takeaways<br/>takeaways.json"]
    SUMMARY["generate_summary<br/>summary_plan.json"]
    VISUALS["plan_visuals<br/>visual_plan.json"]
    AUDIO["create_audio<br/>WAV + MP3 + timing"]
    RENDER["render_scenes<br/>MP4 cảnh + complete.json"]
    ASSEMBLE["assemble<br/>video.mp4 + subtitles.ass + result.json"]

    INPUTS --> VISION
    VISION --> CONTENT
    CONTENT --> VERIFIED
    VISION --> VERIFIED
    VERIFIED --> NARRATION
    VISION --> NARRATION
    VERIFIED --> TAKEAWAYS
    VISION --> TAKEAWAYS
    NARRATION --> TAKEAWAYS
    VERIFIED --> SUMMARY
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

| # | Giai đoạn LangGraph | Dữ liệu đầu vào | Tệp chính được tạo | Công việc |
|---:|---|---|---|---|
| 1 | `analyze_images` | Ảnh nguồn | `vision.json` | Phân tích từng ảnh, giữ đúng thứ tự ảnh, phân loại và ghi lại những gì nhìn thấy. |
| 2 | `enrich_content` | `vision.json` | `content.json` | Tách sự kiện có căn cứ, nhận định, phần còn thiếu và mạch nội dung. |
| 3 | `verify_content` | `content.json`, `vision.json`, chủ đề và ghi chú nguồn | `verified_content.json` | Đối chiếu bản nháp với toàn bộ bằng chứng, hạ cấp nội dung chưa được hỗ trợ và xuất bản nội dung đã kiểm tra cho các bước sau. |
| 4 | `write_narration` | `verified_content.json`, `vision.json` | `narration_plan.json` | Viết lời thoại theo thứ tự và ghép từng đoạn với ảnh phù hợp. |
| 5 | `extract_takeaways` | Nội dung đã kiểm tra, kết quả phân tích ảnh và lời thoại | `takeaways.json` | Chọn tối đa ba ý chính có bằng chứng; ghi rõ nếu bằng chứng chưa đủ. |
| 6 | `generate_summary` | Nội dung đã kiểm tra, lời thoại và ý chính | `summary_plan.json` | Tạo phần tóm tắt rỗng khi tắt, hoặc đúng hai cảnh khi bật. |
| 7 | `plan_visuals` | Lời thoại, kết quả phân tích ảnh và ảnh nguồn | `visual_plan.json` | Chọn hình ảnh hoặc thẻ chữ cho từng đoạn biên tập. |
| 8 | `create_audio` | Lời thoại biên tập và phần tóm tắt | `audio/narration.json`, WAV, MP3 | Ghép lời thoại, tạo hoặc dùng lại âm thanh từng câu, kiểm tra ngôn ngữ và lập dòng thời gian. |
| 9 | `render_scenes` | Kế hoạch hình ảnh, phần tóm tắt, thời lượng, phân loại ảnh và ảnh nguồn | `render/complete.json`, các clip MP4 | Dựng cảnh biên tập, cảnh tóm tắt và cảnh kết do hệ thống tạo. |
| 10 | `assemble` | Các cảnh, âm thanh, nhạc tùy chọn, kế hoạch nội dung để tính số cảnh | `result.json`, MP4, ASS, usage | Ghép cảnh, chèn phụ đề, phối âm, mã hóa và kiểm tra video bằng `ffprobe`. |

> **Lưu ý về kiểm tra tệp:** `render_scenes` đọc phân loại ảnh và ảnh nguồn,
> trong khi bản ghi chỉ theo dõi kế hoạch hình ảnh, kế hoạch tóm tắt và thời lượng lời thoại. Phần lớn thay đổi
> vẫn được phát hiện nhờ các bước trước đó; tuy nhiên, nếu một bước chạy lại tạo ra tệp đầu ra giống
> hệt dù dữ liệu đầu vào trực tiếp đã đổi, bản ghi có thể không phát hiện thay đổi đó. Chẳng hạn,
> phân loại ảnh có thể làm thay đổi cách ảnh được bố trí dù `visual_plan.json` không đổi. `assemble`
> cũng đọc kế hoạch biên tập và tóm tắt để tính số cảnh; hiện các thay đổi này thường được theo dõi
> gián tiếp qua những phụ thuộc đã khai báo.

Nếu phản hồi có cấu trúc không đạt yêu cầu, `PromptRunner` gửi lại yêu cầu cho mô hình AI thêm tối đa
một lần kèm hướng dẫn sửa lỗi. Lớp kết nối nhà cung cấp tự thử lại khi gặp lỗi tạm thời. Hệ thống vẫn ghi
nhận mức sử dụng sau mọi lần gọi bị tính phí, kể cả khi phản hồi không hợp lệ. Sau khi thử lại bước
lập kế hoạch hình ảnh, hệ thống có thể sửa riêng ánh xạ ảnh của các cảnh chi tiết từ
`source_image_index` đã được xác minh trong lời thoại; lỗi nội dung, số cảnh, bằng chứng hoặc hợp đồng
khác vẫn sẽ bị báo lỗi rõ ràng.

### Quy tắc riêng cho phần tóm tắt

`SummaryPlan` không làm thay đổi `NarrationPlan` hay `VisualPlan` biên tập đã lưu. Khi tạo âm thanh và
dựng cảnh:

1. ID của các đoạn biên tập được giữ nguyên;
2. ID của cảnh tóm tắt bắt đầu ngay sau đoạn biên tập cuối cùng;
3. mỗi cảnh tóm tắt là một thẻ chữ, không dùng ảnh nguồn;
4. quy tắc mỗi ảnh nguồn ứng với một cảnh chỉ áp dụng cho phần biên tập; và
5. cảnh kết vẫn do hệ thống dựng riêng.

Nếu lời thoại của cảnh tóm tắt dài hơn giới hạn của định dạng đã chọn, hệ thống có thể yêu cầu sửa
riêng phần lời thoại đó một lần. Sau khi sửa, hệ thống lưu lại `summary_plan.json`, cập nhật receipt
rồi thử tạo âm thanh lại. Nếu vẫn vượt giới hạn, giai đoạn sẽ báo lỗi thay vì tiếp tục với kết quả
không đạt yêu cầu.

## Tạo âm thanh, hình ảnh và đồng bộ thời gian

```mermaid
flowchart LR
    EDIT["Lời thoại biên tập"] --> MERGE["Ghép với SummaryPlan"]
    SUMMARY["Kế hoạch tóm tắt"] --> MERGE
    MERGE --> LANG["Kiểm tra ngôn ngữ và cách đọc số"]
    LANG --> SPLIT["Tách câu, loại câu trùng"]
    SPLIT --> TTS["CachingTTS + TTSProvider<br/>giới hạn số tác vụ song song"]
    TTS --> CACHE["Kho WAV dùng lại"]
    TTS --> TIMELINE["Dòng thời gian âm thanh chính xác"]
    TIMELINE --> WAV["Tệp WAV hoàn chỉnh"]
    WAV --> MP3["Tệp MP3 lời thoại"]
    TIMELINE --> SUB["Các mốc phụ đề ASS"]
    TIMELINE --> SCHEDULE["Lịch dựng cảnh theo khung hình"]
    VISUAL["Kế hoạch hình ảnh + thẻ chữ tóm tắt"] --> RENDER["Dựng các cảnh song song"]
    IMAGES["Ảnh nguồn đã chuẩn hóa"] --> RENDER
    SCHEDULE --> RENDER
    RENDER --> CLOSE["Dựng cảnh kết"]
    CLOSE --> CONCAT["Ghép các clip"]
    SUB --> BURN["Chèn phụ đề vào hình"]
    WAV --> MIX["Phối lời thoại với nhạc"]
    MUSIC["Nhạc nền nếu có"] --> MIX
    CONCAT --> BURN --> MIX --> ENCODE["Mã hóa H.264 / AAC + faststart"]
    ENCODE --> PROBE["ffprobe kiểm tra video và thời lượng"]
    PROBE --> VIDEO["Tệp MP4 hoàn chỉnh"]
```

`NarrationBuilder` chỉ tổng hợp mỗi câu khác nhau một lần và giới hạn số yêu cầu chuyển văn bản thành
giọng nói (TTS) chạy song song.
Sau đó, hệ thống ghép các câu thành từng đoạn, thêm khoảng nghỉ và phần đệm cuối cảnh, bảo đảm cảnh
mở đầu và các cảnh có thời lượng tối thiểu theo yêu cầu. Cuối lời thoại có thêm một khoảng lặng dành
cho cảnh kết.

Các mốc bắt đầu/kết thúc được tính trên toàn bộ dòng thời gian âm thanh. Số khung hình của mỗi cảnh
được tính từ các mốc cộng dồn đã làm tròn, tránh để sai số làm tròn tăng dần qua từng cảnh.

Giai đoạn ghép video sẽ:

1. ghép các clip cảnh theo thứ tự;
2. chèn phụ đề ASS đúng thời điểm từng câu;
3. chuẩn hóa âm lượng lời thoại;
4. nếu có nhạc nền, lặp hoặc cắt cho vừa thời lượng, làm mờ đầu/cuối và tự giảm nhạc khi có lời;
5. mã hóa video H.264 và âm thanh AAC, bật `faststart`; và
6. dùng `ffprobe` kiểm tra video có cả hình lẫn tiếng, đồng thời so sánh thời lượng với lời thoại.

## Cấu trúc tệp và trạng thái

Các tệp của mỗi công việc được lưu dưới thư mục mang `job_id` tương ứng:

```text
jobs/<job_id>/
  inputs/
    images/<tên gốc>
    music/<tên gốc>
  vision.json
  content.json
  verified_content.json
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
    enrich_content.json
    verify_content.json
    write_narration.json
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

### Bản ghi kiểm tra từng giai đoạn

Mỗi tệp `stages/<node>.json` ghi lại:

```json
{
  "spec": "<mã SHA-256 của JobSpec dạng JSON>",
  "dependencies": {
    "jobs/<job_id>/<dependency-key>": "<sha256>"
  },
  "outputs": {
    "jobs/<job_id>/<output-key>": "<sha256>"
  }
}
```

Hệ thống chỉ xem một giai đoạn còn hợp lệ khi:

- mã băm của `JobSpec` không đổi;
- các tệp đầu vào trực tiếp và mã băm của chúng khớp;
- danh sách tệp đầu ra khớp với giai đoạn;
- mọi tệp đầu ra đều tồn tại; và
- mã băm của từng tệp khớp với bản ghi.

Như vậy, hệ thống không chỉ dựa vào việc một tệp đánh dấu giai đoạn có tồn tại hay không.
`render/closing.json` lưu thời điểm tạo cảnh kết để có thể dùng lại cảnh đó khi chạy lại. Đây là tệp
hỗ trợ, không nằm trong danh sách đầu ra mà bản ghi kiểm tra của `render_scenes` theo dõi.

### Thông tin lưu cho mỗi công việc

Mỗi `JobRecord` có các trường:

| Trường | Ý nghĩa |
|---|---|
| `job_id` | Mã định danh duy nhất của công việc. |
| `spec` | Nội dung `JobSpec`, lưu dưới dạng JSON/JSONB. |
| `status` | Trạng thái: `queued`, `running`, `succeeded` hoặc `failed`. |
| `attempts` | Số lần công việc đã bắt đầu chạy. |
| `error` | Tên loại lỗi và thông báo gần nhất, có giới hạn độ dài. |
| `result` | Kết quả thành công gần nhất, nếu có. |
| `created_at` / `updated_at` | Thời điểm tạo/cập nhật do backend lưu; dataclass trong bộ nhớ không có hai trường này. |

Các bảng checkpoint LangGraph do checkpointer tự quản lý, tách biệt với bảng lưu thông tin công việc.

## Lưu trữ và tiếp tục sau sự cố

Hệ thống lưu dữ liệu ở hai nơi, tùy theo mục đích:

| Nơi lưu | Dữ liệu | Cách triển khai |
|---|---|---|
| Kho tệp (`ArtifactStore`) | Tệp đầu vào, kết quả từng giai đoạn, bản ghi kiểm tra, usage, cache TTS, clip cảnh, âm thanh, phụ đề và video cuối | `LocalArtifactStore` trong `ARTIFACT_DIR` |
| Kho trạng thái và điểm tiếp tục | Thông tin công việc, số lần chạy, khóa, kết quả và tiến độ LangGraph | Bộ nhớ, SQLite hoặc PostgreSQL |

`STORAGE_BACKEND` chỉ chọn nơi lưu trạng thái và checkpoint; các tệp vẫn được lưu trong
`ARTIFACT_DIR`. Vì vậy, nếu nhiều worker cùng dùng PostgreSQL, chúng cũng phải truy cập được cùng một
thư mục artifact có quyền ghi.

### Cách hệ thống tiếp tục công việc

Với mỗi giai đoạn, hệ thống làm như sau:

```mermaid
flowchart TD
    NODE["Bắt đầu một giai đoạn"] --> RECEIPT{"Bản ghi kiểm tra còn khớp?"}
    RECEIPT -- Có --> ANALYZE{"Có phải analyze_images?"}
    ANALYZE -- Không --> SKIP["Dùng lại kết quả, bỏ qua giai đoạn"]
    ANALYZE -- Có --> INPUT{"Tệp đầu vào có khớp mã băm trong JobSpec?"}
    INPUT -- Có --> SKIP
    INPUT -- Không --> INVALID
    RECEIPT -- Không --> STALE{"Đã có kết quả hoặc bản ghi cũ?"}
    STALE -- Có --> INVALID["Xóa đầu ra cũ và bản ghi kiểm tra"]
    STALE -- Không --> RUN["Chạy giai đoạn"]
    INVALID --> RUN
    RUN --> VALIDATE{"Dữ liệu và tệp đầu ra hợp lệ?"}
    VALIDATE -- Không --> FAILED["Báo lỗi; không ghi bản kiểm tra"]
    VALIDATE -- Có --> WRITE["Ghi bản kiểm tra"]
    WRITE --> NEXT["Lưu điểm tiếp tục trước giai đoạn sau"]
    SKIP --> NEXT
```

Checkpoint và bản ghi kiểm tra giúp xử lý hai tình huống khác nhau:

- checkpoint ghi nhớ giai đoạn tiếp theo sau khi một bước hoàn tất;
- bản ghi kiểm tra xác nhận tệp đầu ra của giai đoạn vẫn khớp với yêu cầu và dữ liệu đầu vào;
- cache TTS lưu âm thanh từng câu, tránh phải gọi lại dịch vụ cho câu đã tạo xong; và
- các clip cảnh đã lưu có thể được dùng lại nếu giai đoạn dựng cảnh bị gián đoạn.

Nếu checkpoint đã cũ, hoặc báo hoàn tất nhưng tệp không còn hợp lệ, quy trình xóa checkpoint của công
việc và bắt đầu duyệt lại từ đầu. Những tệp vẫn hợp lệ sẽ được giữ lại, không phải tạo lại.

Quy trình không thể tự khôi phục ảnh hoặc nhạc nguồn bị thiếu/hỏng. Giai đoạn `analyze_images` so sánh
tệp với mã băm trong `JobSpec` và báo lỗi nếu chúng không khớp. Khi gửi lại cùng yêu cầu, hệ thống
lưu lại đúng các byte đầu vào trước khi tạo mới hoặc dùng lại công việc.

### Các backend lưu trạng thái

| Backend | Lưu công việc và checkpoint | Cách khóa công việc | Phù hợp với |
|---|---|---|---|
| `memory` | Dữ liệu trong bộ nhớ của tiến trình và `InMemorySaver` | Khóa thread-safe trong cùng tiến trình | Kiểm thử hoặc chạy tạm trên một tiến trình |
| `sqlite` | Tệp SQLite chính và database checkpoint LangGraph riêng | `BEGIN IMMEDIATE` trong database khóa riêng cho từng công việc | Chạy ổn định trên máy cá nhân hoặc một máy chủ |
| `postgres` | Bảng `video_jobs` và các bảng checkpoint LangGraph | Khóa advisory theo session: `pg_try_advisory_lock` | Triển khai nhiều worker |

SQLite và PostgreSQL thử lấy khóa ngay, không chờ worker khác hoàn tất. PostgreSQL tự giải phóng khóa
khi kết nối của worker đóng, tránh để lại khóa bị kẹt.

## Ranh giới giữa AI và xử lý media

### Các nhà cung cấp AI và giọng nói

`LLMProvider` gửi yêu cầu tạo nội dung theo cấu trúc dữ liệu (schema) và chuẩn hóa thông tin mức sử
dụng. `TTSProvider` trả về âm thanh WAV dạng PCM. Trước khi lưu kết quả, `PromptRunner` kiểm tra dữ
liệu và các quy tắc nghiệp vụ; nếu cần, nó yêu cầu mô hình AI sửa lại một lần.

Nhà cung cấp được chọn cho từng công việc:

- Tạo nội dung và phân tích ảnh: Google, OpenAI, Anthropic hoặc OpenRouter.
- Chuyển văn bản thành giọng nói: Google, OpenAI hoặc OpenRouter.
- Với Python/API, lựa chọn ghi rõ trong yêu cầu được ưu tiên hơn cấu hình môi trường.
- CLI chuyển các giá trị trong tệp cấu hình và các cờ dòng lệnh thành cùng những trường của yêu cầu.

`CachingTTS` lưu mỗi đoạn âm thanh theo nhà cung cấp, mô hình, nguyên văn câu cần đọc, mã ngôn ngữ
giọng nói, giọng đã chọn và phong cách đọc. Bộ nhớ đệm (cache) dùng chung giữa các công việc, vì cùng
một câu với cùng thiết lập có thể dùng lại an toàn.

### Các thành phần xử lý hình ảnh và video

- `ImageLibrary` xoay ảnh theo thông tin EXIF, chuẩn hóa ảnh và giữ đúng thứ tự đầu vào.
- `FrameComposer` và `SceneRenderer` bố trí ảnh, chữ và vùng an toàn theo loại nội dung.
- `FFmpeg` chạy các tác vụ video với số tiến trình xử lý song song và luồng CPU được giới hạn.
- `AssSubtitleWriter` tạo phụ đề ASS theo thời điểm từng câu và các từ cần nhấn.
- `VideoAssembler` ghép cảnh, chèn phụ đề, phối âm và mã hóa video.
- `ffprobe` xác nhận tệp có cả hình lẫn tiếng và đo thời lượng; hệ thống so sánh thời lượng này với
  dòng thời gian lời thoại.

## Mô hình triển khai

Khi dùng hàng đợi để xử lý bền vững, hãy tách bước đăng ký công việc khỏi bước tạo video. Ứng dụng
gửi yêu cầu để lưu công việc rồi chỉ đưa `job_id` vào hàng đợi. Worker dùng chung kho trạng thái và
thư mục artifact, sau đó gọi `execute(job_id)`.

Mọi tiến trình xử lý (worker) phải có cùng:

- phiên bản package Python và các cài đặt tạo video đã cố định;
- thông tin đăng nhập và mô hình AI của nhà cung cấp;
- cấu hình trạng thái: `DATABASE_URL` hoặc đường dẫn đến tệp SQLite;
- thư mục `ARTIFACT_DIR` dùng chung và có quyền ghi;
- FFmpeg, `ffprobe`, libass và các phông chữ cần thiết.

Sơ đồ triển khai:

```mermaid
flowchart LR
    CLIENT["Ứng dụng gửi yêu cầu / bộ điều phối"] --> QUEUE["Hàng đợi công việc"]
    CLIENT --> API["Creator lưu công việc"]
    API --> STORE["PostgreSQL dùng chung<br/>trạng thái + checkpoint"]
    API --> FS["Thư mục artifact dùng chung"]
    QUEUE --> W1["Worker 1<br/>execute(job_id)"]
    QUEUE --> W2["Worker 2<br/>execute(job_id)"]
    W1 --> STORE
    W2 --> STORE
    W1 --> FS
    W2 --> FS
    W1 --> PROVIDERS["Nhà cung cấp AI / giọng nói"]
    W2 --> PROVIDERS
```

Không dùng chế độ `memory` khi có nhiều tiến trình. Cũng không đưa dữ liệu ảnh hay video vào thông tin
của hàng đợi. PostgreSQL điều phối trạng thái và checkpoint; các tệp lớn được lưu trong thư mục
artifact dùng chung.

## Bản đồ mã nguồn

| Khu vực | Tệp chính |
|---|---|
| API công khai | `leo_video_creator/__init__.py`, `leo_video_pipeline/__init__.py` |
| CLI và đọc cấu hình JSON | `leo_video_pipeline/cli.py`, `leo_video_creator/__main__.py`, `shell/create-video.sh` |
| Yêu cầu và các thao tác công khai | `leo_video_pipeline/core_api.py` |
| Mô hình công việc và cách tạo định danh | `leo_video_pipeline/jobs.py` |
| Ghép nối các thành phần khi khởi động | `leo_video_pipeline/runtime.py` |
| Vòng đời công việc, khóa và kiểm tra kết quả | `leo_video_pipeline/service.py`, `storage/` |
| Các giai đoạn xử lý và bản ghi kiểm tra | `leo_video_pipeline/pipeline.py` |
| Schema dữ liệu đầu ra | `leo_video_pipeline/models.py` |
| Yêu cầu gửi cho AI và quy tắc kiểm tra | `leo_video_pipeline/prompts.py` |
| Kết nối nhà cung cấp, thử lại và cache TTS | `leo_video_pipeline/ai/` |
| Kiểm tra ngôn ngữ, âm thanh PCM và thời gian | `leo_video_pipeline/text.py`, `leo_video_pipeline/audio.py` |
| Ảnh, phông chữ và dựng cảnh | `leo_video_pipeline/visuals.py` |
| Phụ đề ASS và ghép video | `leo_video_pipeline/subtitles.py`, `leo_video_pipeline/assembler.py` |
| Chạy FFmpeg và kiểm tra media | `leo_video_pipeline/media.py` |
| Chép tệp đầu ra an toàn | `leo_video_pipeline/delivery.py` |

Xem [Ghi chú dành cho nhà phát triển](developer-notes.md) để biết cách gửi yêu cầu và tích hợp ứng
dụng. Xem [Loại nội dung](content-types-vi.md) để chọn chiến lược biên tập và tìm hiểu các trường
của yêu cầu.
