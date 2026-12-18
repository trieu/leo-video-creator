# Loại nội dung và hình thức phân phối

[Quay lại README](../README.md) · [English version](content-types.md)

LEO tách biệt **video cần truyền đạt điều gì** khỏi **video được trình bày như thế nào**:

- `content_type` chọn chiến lược biên tập: mục đích đối với người xem, cách xử lý bằng chứng, cấu trúc
  tường thuật, hướng dẫn giọng đọc, mở đầu, ngôn ngữ hình ảnh và cách xếp hạng nội dung tóm tắt.
- `distribution_type` chọn hình thức phân phối: giới hạn số đoạn biên tập, nhịp độ, độ dài câu,
  độ dài tiêu đề/chú thích, thời điểm hook và mật độ hình ảnh.

Mỗi yêu cầu kết hợp đúng một giá trị từ mỗi chiều. Cùng một `PromptStrategy` được dùng cho phân tích
thị giác, làm giàu nội dung, lời thoại, kế hoạch hình ảnh, trích ý chính và tạo phần tóm tắt. Giá trị
không xác định sẽ bị từ chối, không âm thầm ánh xạ sang chiến lược khác.

## Mục lục

- [Ma trận loại nội dung](#ma-trận-loại-nội-dung)
- [Cách chọn loại nội dung](#cách-chọn-loại-nội-dung)
- [Ma trận phân phối](#ma-trận-phân-phối)
- [Kết hợp nội dung và phân phối](#kết-hợp-nội-dung-và-phân-phối)
- [Luồng áp dụng chiến lược đầu-cuối](#luồng-áp-dụng-chiến-lược-đầu-cuối)
- [Cảnh mở đầu](#cảnh-mở-đầu)
- [Phần biên tập, tóm tắt và cảnh đóng](#phần-biên-tập-tóm-tắt-và-cảnh-đóng)
- [Hợp đồng bằng chứng và trích dẫn](#hợp-đồng-bằng-chứng-và-trích-dẫn)
- [Hợp đồng ngôn ngữ](#hợp-đồng-ngôn-ngữ)
- [Quy tắc yêu cầu và tương thích](#quy-tắc-yêu-cầu-và-tương-thích)
- [Ví dụ](#ví-dụ)
- [Tham chiếu trường yêu cầu](#tham-chiếu-trường-yêu-cầu)

## Ma trận loại nội dung

| `content_type` | Trường hợp sử dụng phù hợp | Kết quả mong muốn cho người xem | Trọng tâm bằng chứng và tường thuật | Giọng đọc và hình ảnh ưu tiên | Không dùng để |
|---|---|---|---|---|---|
| `learning` | Giải thích khái niệm, hướng dẫn, quy trình, onboarding, đào tạo, giáo dục công nghệ/khoa học | Hiểu cơ chế hoặc khái niệm, nhớ định nghĩa và áp dụng bài học được hỗ trợ | Giải thích tuần tự, ví dụ cụ thể, quan hệ nhân quả có bằng chứng, xử lý hiểu lầm khi phù hợp, điểm ghi nhớ | Giọng giáo viên rõ ràng, ấm áp; sơ đồ, định nghĩa, chuỗi bước, so sánh và nguyên tắc | Bịa ví dụ, cơ chế, quan hệ nhân quả hoặc định nghĩa chuyên môn không có trong tài liệu |
| `creative_ad` | Ý tưởng chiến dịch, câu chuyện sử dụng sản phẩm, launch, ý tưởng vấn đề/giải pháp cho người xem, quảng cáo dựa trên bằng chứng | Cảm nhận một nhu cầu cụ thể và hiểu một giải pháp hoặc lợi ích đáng tin | Nhu cầu khán giả được cung cấp, ý tưởng sáng tạo, lợi ích, bằng chứng hiển thị và CTA chỉ khi đã cung cấp | Giọng quảng cáo tự tin nhưng đáng tin; bối cảnh sử dụng sản phẩm thật và thẻ lợi ích ngắn | Bịa hiệu suất, an toàn, giải thưởng, testimonial, khan hiếm, giá, ưu đãi hoặc cam kết |
| `business_report` | Báo cáo KPI, dashboard, cập nhật thị trường, báo cáo tài chính/vận hành, brief rủi ro và quyết định | Rút ra kết luận hỗ trợ quyết định, hiểu so sánh/giới hạn và nhận diện tác động | Chỉ số, kỳ, đơn vị, mẫu số, so sánh, rủi ro, bất định, tác động và bước tiếp theo; không ước lượng KPI thiếu | Giọng executive đo đạc; biểu đồ/bảng rõ, thẻ KPI, xu hướng, so sánh và rủi ro; OCR dùng ảnh độ phân giải cao và suy luận thị giác medium | Bổ sung giá trị thiếu, làm trơn dữ liệu mâu thuẫn, suy ra nhân quả hoặc đổi mẫu số/kỳ của chỉ số |
| `book_summary` | Tóm tắt trang/chương, sơ đồ lập luận, đoạn trích có chú thích, tài liệu bài giảng dựa trên sách | Hiểu luận điểm, quan hệ, lập luận, ứng dụng và giới hạn theo nội dung sách đã cung cấp | Tuyên bố của tác giả tách khỏi diễn giải; luận đề và logic chỉ từ nội dung sách được cung cấp | Giọng giáo viên thấu đáo, điềm tĩnh; trang sách, bản đồ khái niệm, luồng lập luận, thẻ trích dẫn hoặc bìa khi phù hợp | Suy ra nội dung, luận đề, câu trích dẫn hoặc bài học từ tiêu đề, bìa hay metadata thư mục |
| `promotional` | Định vị thương hiệu, giới thiệu sản phẩm/dịch vụ, quảng bá sự kiện, chiến dịch lợi ích, CTA theo đối tượng | Hiểu giá trị hỗ trợ, lý do phù hợp và hành động đáng tin | Đối tượng, lợi ích, vị trí thương hiệu, bằng chứng, một hành động mong muốn, tách biệt quảng bá với fact | Giọng tự tin hướng đến đối tượng; asset thương hiệu được cung cấp, thẻ lợi ích và offer thật | Bịa logo, giao diện, testimonial, giảm giá, xếp hạng, kết quả, tính khẩn cấp hoặc CTA/liên hệ |
| `documentary` | Giải thích lịch sử, câu chuyện địa phương/cộng đồng, chủ đề điều tra hoặc bối cảnh, documentary con người/quy trình | Hiểu bối cảnh, niên đại, góc nhìn, ý nghĩa, hệ quả và bất định | Bằng chứng đáng tin, mốc thời gian, con người/địa điểm/tài liệu, nhiều góc nhìn liên quan, hệ quả, diễn giải hạn chế | Giọng documentary đo đạc; ảnh thật, địa điểm, tài liệu, timeline và thẻ bối cảnh tiết chế | Suy ra danh tính, ý định, chronology, sự kiện không thấy hoặc cảnh/sự chắc chắn mang tính kịch hóa |
| `news_analysis` | Một diễn biến có ngày, thay đổi chính sách, phân tích sự cố, sự kiện thị trường, giải thích current affairs có nguồn | Hiểu điều gì thay đổi, ai nói gì, vì sao quan trọng và câu hỏi nào còn mở | Ngày, provenance, reporting, claim có nguồn, diễn giải, lý giải cạnh tranh, bất định và tác động với người xem | Giọng analyst bình tĩnh, chính xác; ảnh nguồn, timeline, dữ liệu được hỗ trợ và attribution trong lời thoại | Coi tiêu đề/screenshot là xác minh độc lập, bịa chuỗi nhân quả, bỏ ngày/provenance hoặc dùng ngôn ngữ giật gân |

Loại nội dung là chính sách diễn giải, không phải quyền mở rộng tập bằng chứng. Không chiến lược nào
cho phép duyệt web, kiểm chứng bên ngoài hoặc bịa dữ kiện bị thiếu.

## Cách chọn loại nội dung

### Các loại dễ nhầm

- **`creative_ad` và `promotional`**
  Chọn `creative_ad` cho một hook sáng tạo tập trung, căng thẳng đối tượng, giải pháp và lợi ích được
  hỗ trợ. Chọn `promotional` cho định vị thương hiệu rộng hơn, value proposition rõ và hành động đáng tin.

- **`business_report` và `documentary`**
  Chọn `business_report` khi độ đúng số, định nghĩa chỉ số, thời kỳ, đơn vị, so sánh, rủi ro và quyết
  định là trung tâm. Chọn `documentary` khi chronology, con người, địa điểm, nhiều góc nhìn và ý nghĩa
  rộng hơn là trung tâm.

- **`news_analysis` và `documentary`**
  Chọn `news_analysis` cho một diễn biến cụ thể có ngày, điều đã thay đổi, attribution, diễn giải
  cạnh tranh và ý nghĩa hiện tại. Chọn `documentary` cho chủ đề thực tế rộng hơn, kéo dài theo lịch
  sử hoặc chủ đề.

- **`book_summary` và `learning`**
  Chọn `book_summary` khi phải trung thành với lập luận của một tác giả cụ thể. Chọn `learning` khi
  mục tiêu là dạy khái niệm độc lập với lập luận của tác giả.

- **`business_report` và `learning`**
  Chọn `business_report` cho diễn giải executive dựa trên chỉ số. Chọn `learning` khi nhiệm vụ chính
  là giải thích khái niệm hoặc cơ chế thay vì hỗ trợ quyết định từ báo cáo.

### Câu hỏi chọn nhanh

1. Định nghĩa số liệu và quyết định kinh doanh là trọng tâm? Dùng `business_report`.
2. Nguồn mô tả một diễn biến có ngày và nhiều claim cạnh tranh? Dùng `news_analysis`.
3. Người xem cần học một cơ chế hoặc khái niệm? Dùng `learning`.
4. Cần tóm tắt trung thành nội dung của tác giả trong sách? Dùng `book_summary`.
5. Khung chính là chủ đề lịch sử, chủ đề hoặc bối cảnh con người? Dùng `documentary`.
6. Đây là một ý tưởng chiến dịch tập trung? Dùng `creative_ad`.
7. Đây là định vị thương hiệu rộng hơn và một hành động đáng tin? Dùng `promotional`.

## Ma trận phân phối

| `distribution_type` | Trường hợp sử dụng | Giới hạn đoạn biên tập | Hình dạng khuyến nghị | Thời lượng thường dùng | Mục tiêu câu | Giới hạn hình ảnh/chữ | Mục tiêu hook |
|---|---|---:|---|---|---|---|---|
| `long_form` | Explainer đầy đủ, report, documentary hoặc news analysis, training, tổng hợp sách chi tiết | 3-16 | Mục tiêu 6-10 đoạn | Thường 8-22 giây/đoạn | Lý tưởng 8-18 từ | Tiêu đề tối đa 7 từ; chú thích tối đa 14 từ; đủ không gian cho bằng chứng và chữ đọc được trên điện thoại | Gây chú ý trong 3 giây lời thoại đầu |
| `short_form` | Clip xã hội, giáo dục nhanh, điểm nổi bật executive, teaser chiến dịch, explainer nhanh | 3-6 | Mục tiêu 3-6 đoạn | Thường 3-8 giây/đoạn | Lý tưởng 5-12 từ | Tiêu đề tối đa 4 từ; chú thích tối đa 9 từ; một ý chi phối mỗi card | Hook mạnh nhất trong câu nói đầu, trong 1-2 giây và không chào hỏi |

Khoảng số đoạn là biên giới validation bắt buộc. Hình dạng sinh khuyến nghị chỉ là hướng dẫn prompt,
không bảo đảm mọi kết quả chấp nhận nằm giữa khoảng.

### Tương tác quan trọng với số ảnh

Khi có ảnh nguồn, kế hoạch lời thoại biên tập bắt buộc có đúng:

```text
1 đoạn mở đầu + 1 đoạn giải thích cho mỗi ảnh đầu vào
```

Số lượng chính xác đó cũng phải nằm trong khoảng của distribution:

| Distribution | Số ảnh đầu vào để ánh xạ chính xác và được chấp nhận |
|---|---:|
| `long_form` | 2-15 ảnh |
| `short_form` | 2-5 ảnh |

Một ảnh không đủ để đạt tối thiểu ba đoạn biên tập. Quá nhiều ảnh sẽ bị narration validation từ chối
thay vì bị loại âm thầm. Khi không có ảnh, áp dụng khoảng thông thường 3-16 hoặc 3-6.

## Kết hợp nội dung và phân phối

Mọi loại nội dung đều kết hợp được với cả hai hình thức phân phối:

| `content_type` | Trường hợp `long_form` | Trường hợp `short_form` |
|---|---|---|
| `learning` | Tiến trình khái niệm đầy đủ với ví dụ, tương phản và recap | Một cơ chế hoặc bài học với ví dụ hình ảnh mạnh nhất |
| `creative_ad` | Câu chuyện chiến dịch với căng thẳng, giải pháp, bằng chứng và CTA được hỗ trợ | Một proposition vấn đề/lợi ích và một điểm chứng minh |
| `business_report` | Kết luận executive, định nghĩa KPI, so sánh, rủi ro và quyết định | Một chỉ số tiêu đề được hỗ trợ và một hệ quả |
| `book_summary` | Luận đề trung tâm, lập luận chính, quan hệ và ứng dụng có hỗ trợ | Một lập luận hoặc phân biệt trung tâm từ trang đã cung cấp |
| `promotional` | Đối tượng, value proposition, lợi ích khác biệt, bằng chứng và hành động | Một outcome theo lợi ích và hành động ngắn được hỗ trợ |
| `documentary` | Chronology, bối cảnh, góc nhìn, hệ quả và kết luận | Một fact, căng thẳng hoặc khoảnh khắc định nghĩa có bối cảnh tiết chế |
| `news_analysis` | Điều thay đổi, claim nguồn, diễn giải cạnh tranh, nhân quả/hệ quả và câu hỏi mở | Một thay đổi có ngày, vì sao quan trọng và bất định/attribution mạnh nhất |

`short_form` không ép mọi thành phần chiến lược vào thời lượng ngắn. Prompt chọn các điểm được hỗ trợ
quan trọng nhất. CTA, ví dụ, phân tích rủi ro, chronology hoặc diễn giải cạnh tranh chỉ xuất hiện khi
bằng chứng cung cấp cho điều đó.

## Luồng áp dụng chiến lược đầu-cuối

```mermaid
flowchart TD
    REQ["VideoJobRequest<br/>content_type + distribution_type"]
    STRATEGY["PromptStrategy<br/>một content strategy + một distribution strategy"]
    VISION["Phân tích thị giác<br/>ưu tiên đọc theo content"]
    CONTENT["Content brief<br/>fact / claim / interpretation / gap"]
    NARRATION["Lời thoại biên tập<br/>audio-first, ngôn ngữ an toàn, gắn ảnh"]
    TAKEAWAYS["Trích ý chính<br/>xếp hạng theo content type"]
    SUMMARY["Kế hoạch tóm tắt<br/>giới hạn copy/runtime theo distribution"]
    VISUALS["Kế hoạch hình ảnh<br/>layout theo content + ánh xạ ảnh 1-1"]
    AUDIO["Timeline audio<br/>TTS từng câu và timing"]
    RENDER["Cảnh và cảnh đóng<br/>opening + detail + summary + final card"]

    REQ --> STRATEGY
    STRATEGY --> VISION --> CONTENT --> NARRATION
    NARRATION --> TAKEAWAYS --> SUMMARY
    NARRATION --> VISUALS
    VISION --> VISUALS
    NARRATION --> AUDIO
    SUMMARY --> AUDIO
    SUMMARY --> RENDER
    VISUALS --> RENDER
    AUDIO --> RENDER
```

| Giai đoạn | Ảnh hưởng của content type | Ảnh hưởng của distribution type |
|---|---|---|
| Phân tích thị giác | Chọn thứ cần đọc: khái niệm, offer, chỉ số, trang sách, brand evidence, bối cảnh fact hoặc news provenance. | Không đổi cách đọc trực tiếp; `business_report` riêng biệt ép media/OCR độ phân giải cao và medium thinking. |
| Làm giàu nội dung | Áp mục tiêu và chính sách bằng chứng, đồng thời tách fact, claim có nguồn, diễn giải và khoảng trống. | Chọn mức đầy đủ và thứ tự ưu tiên. |
| Lời thoại biên tập | Định hình lập luận, mục đích, giọng đọc và cách xử lý bằng chứng. | Ép số đoạn, thời lượng, độ dài câu và timing hook. |
| Ý chính | Xếp hạng tối đa ba ý theo từng loại nội dung. | Không đổi tối đa ba ý; ảnh hưởng cách trình bày kết quả phía sau. |
| Tạo summary | Dùng cách xếp hạng và yêu cầu attribution/bất định của content type. | Ép thời lượng cảnh và số từ tiêu đề/chú thích. |
| Kế hoạch hình ảnh | Chọn sơ đồ, metric, ảnh thật, tài liệu, khái niệm, campaign asset hoặc thẻ bối cảnh. | Đổi mật độ chữ, tốc độ và hướng dẫn motion/readability. |
| TTS và render | Dùng hướng dẫn giọng đọc và profile đã kết hợp. | Dùng timing đo được, giới hạn runtime cảnh và readability mobile. |

## Cảnh mở đầu

Mọi video bắt đầu bằng hook chỉ chứa chữ:

- cảnh 1 không được dùng ảnh nguồn;
- cảnh 1 phải có title, caption và highlight;
- title mở đầu phải cụ thể, mô tả rõ, không dùng nhãn chung như `Introduction`;
- segment lời thoại 1 phải có `purpose="hook"`;
- cảnh mở đầu render ít nhất năm giây;
- long form nên tạo chú ý trong ba giây đầu;
- short form nên giao hook mạnh nhất trong câu nói đầu, trong một đến hai giây.

Hành vi mở đầu theo loại nội dung:

| `content_type` | Chiến lược mở đầu |
|---|---|
| `learning` | Một câu hỏi kích thích tò mò hoặc hook khái niệm ngắn. |
| `creative_ad` | Căng thẳng đối tượng tức thời và lợi ích được hỗ trợ; không bịa claim hoặc CTA. |
| `business_report` | Câu hỏi quyết định hoặc headline metric mạnh nhất có hỗ trợ. |
| `book_summary` | Câu hỏi, căng thẳng hoặc ý trung tâm được cung cấp; không bịa luận đề. |
| `promotional` | Outcome phù hợp với đối tượng và value proposition được hỗ trợ. |
| `documentary` | Câu hỏi, yếu tố con người hoặc điều bí ẩn có bằng chứng. |
| `news_analysis` | Điều thay đổi hoặc vì sao quan trọng, trung tính và neo theo ngày. |

Author, contact, website, source credit và CTA cuối là trách nhiệm của renderer và không được lặp lại
trong text cảnh mở đầu.

## Phần biên tập, tóm tắt và cảnh đóng

Thứ tự trình bày:

1. **Mở đầu:** hook text-only có ý nghĩa.
2. **Chi tiết biên tập:** thường là một đoạn giải thích cho mỗi ảnh; hoặc text card nếu không có ảnh.
3. **Tóm tắt:** bốn cảnh text card 9:16 trước cảnh đóng, trừ khi `summary_enabled=False`.
4. **Đóng:** thẻ title/CTA riêng do renderer sở hữu.

### Hợp đồng biên tập

Khi có ảnh nguồn:

- có đúng một đoạn mở đầu cộng một đoạn giải thích cho mỗi ảnh;
- mỗi ảnh được gán đúng một lần;
- `source_image_index` của lời thoại phải khớp `image_index` của cảnh;
- mở đầu là text card biên tập duy nhất;
- ánh xạ chi tiết dựa trên bằng chứng, còn manifest index giữ thứ tự nguồn xác định;
- số liệu trong title/caption/highlight được kiểm tra với text/evidence nhìn thấy trong ảnh đã chọn;
- không dùng lại ảnh.

Khi không có ảnh, kế hoạch hình ảnh vẫn có thể dùng text card cho các đoạn, nhưng một segment vẫn chỉ
ứng với một scene.

### Hợp đồng tóm tắt

Khi `summary_enabled=True`, pipeline:

1. đọc toàn bộ content brief, bằng chứng ảnh, source notes và lời thoại biên tập;
2. trích tối đa ba ý khác nhau đã xếp hạng và có bằng chứng cụ thể;
3. ghi rõ evidence gap nếu chưa có đủ ba ý;
4. tạo đúng bốn cảnh:
   - cảnh 1: tổng quan key takeaways;
   - cảnh 2: ý hạng 1;
   - cảnh 3: ý hạng 2;
   - cảnh 4: ý hạng 3 hoặc thông báo rõ khoảng trống bằng chứng;
5. render thành text card 9:16 bản địa hóa, không dùng ảnh nguồn; và
6. chèn ngay trước cảnh đóng.

Summary card dùng giới hạn distribution và hướng dẫn ranking của content type. Nếu thiếu rank, cảnh
ảnh hưởng sẽ diễn đạt giới hạn bằng chứng thay vì bịa ý. Nếu lời thoại summary đo được vượt runtime,
pipeline có thể sửa riêng summary đúng một lần; metadata trình bày và cảnh không liên quan phải không
đổi.

Khi `summary_enabled=False`, extraction và summary trả về kết quả rỗng đã validate; video gồm cảnh
biên tập và cảnh đóng.

### Số đếm trong kết quả

`VideoJobResult` tách:

- `editorial_segments`;
- `editorial_content_segments`, không tính mở đầu;
- `summary_segments`;
- `opening_scenes`;
- `closing_scenes`;
- `rendered_scenes`; và
- `segments`, là mọi segment có lời thoại, gồm summary.

## Hợp đồng bằng chứng và trích dẫn

Mọi loại nội dung cùng tuân theo:

- `source_notes`, OCR và bằng chứng nhìn thấy là tài liệu nguồn do người dùng cung cấp, không phải
  xác minh độc lập;
- URL trong `source_notes` chỉ là ngữ cảnh; pipeline hiện tại không fetch hoặc kiểm tra URL;
- `verified_facts`, claim có attribution, `interpretations` và `missing_evidence` được giữ riêng;
- không bịa thống kê, trích dẫn, chronology, citation, nhân quả, guarantee, testimonial, offer,
  outcome hoặc bối cảnh nguồn;
- khi bằng chứng không đủ, thu hẹp nội dung và ghi gap;
- keyword hướng dẫn ưu tiên nhưng không bổ sung fact;
- ngôn ngữ OCR là bằng chứng, không tự động là lời thoại;
- số, ngày, phần trăm, đơn vị và ký hiệu được chuyển thành từ đọc tự nhiên trước TTS;
- source attribution, contact, final title và CTA được render riêng, không lặp trong scene;
- bìa sách, ảnh tin, brand asset, biểu đồ hoặc cover không chứng minh hơn nội dung thực sự hiển thị.

`PromptRunner` validate từng structured response và cho phép một prompt sửa lỗi lần hai. Adapter
provider có thể retry riêng lỗi transport/provider tạm thời. Schema hoặc contract không hợp lệ sẽ thất
bại rõ ràng.

## Hợp đồng ngôn ngữ

`language` áp dụng cho content brief, lời thoại, summary narration và scene text. OCR có thể giữ
nguyên văn nguồn trong evidence inventory, nhưng lời thoại cuối phải đúng ngôn ngữ yêu cầu và không
sao chép câu nguồn ngoài ý muốn.

Mã được hỗ trợ:

| Mã | Ngôn ngữ | Locale |
|---|---|---|
| `vi` | Tiếng Việt | `vi-VN` |
| `en` | Tiếng Anh | `en-US` |
| `ja` | Tiếng Nhật | `ja-JP` |
| `ko` | Tiếng Hàn | `ko-KR` |
| `zh` | Tiếng Trung | `cmn-CN` |
| `fr` | Tiếng Pháp | `fr-FR` |
| `de` | Tiếng Đức | `de-DE` |
| `es` | Tiếng Tây Ban Nha | `es-ES` |
| `th` | Tiếng Thái | `th-TH` |
| `id` | Tiếng Indonesia | `id-ID` |

Alias `vn` được chuẩn hóa thành `vi`. Ngôn ngữ, giọng phù hợp provider, số đọc và chữ số không thể
chuyển an toàn được kiểm tra trước TTS.

## Quy tắc yêu cầu và tương thích

### Validation chung

Qua CLI, JSON metadata và Python:

- `topic` không được rỗng;
- `content_type` phải là một trong bảy giá trị của ma trận;
- `distribution_type` phải là `long_form` hoặc `short_form`;
- tên ảnh phải duy nhất, không chứa dấu phân cách đường dẫn và có extension được hỗ trợ;
- giới hạn mặc định là 40 ảnh, cấu hình qua `MAX_IMAGES`;
- provider và TTS provider phải thuộc enum;
- `summary_enabled` là boolean nghiêm ngặt;
- ngôn ngữ phải được hỗ trợ;
- số ảnh, số đoạn biên tập và khoảng distribution phải tương thích.

### Chọn provider

`provider` điều khiển ngôn ngữ và thị giác, nhận `google`, `openai`, `anthropic` hoặc `openrouter`.
`tts_provider` điều khiển giọng nói, nhận `google`, `openai` hoặc `openrouter`. Anthropic chỉ làm
generation nên cần cấu hình riêng một TTS provider được hỗ trợ.

Override CLI/Python rõ ràng được cố định vào generation settings của job. Bỏ qua hoặc đặt `null` sẽ
giữ cấu hình provider từ môi trường. Việc chọn provider không thay đổi contract bằng chứng hoặc
content type.

## Ví dụ

### CLI: video giáo dục short form

```bash
./create-video.sh \
  --input-dir photos \
  --topic "How vector search works" \
  --content-type learning \
  --distribution-type short_form \
  --language en \
  --no-summary
```

### CLI: phân tích tin tức long form

```bash
./create-video.sh \
  --input-dir photos \
  --topic "What the latest AI regulation changes mean" \
  --content-type news_analysis \
  --distribution-type long_form \
  --language en
```

### Python: yêu cầu theo loại nội dung

```python
from leo_video_creator import VideoJobRequest

learning_clip = VideoJobRequest(
    topic="How vector search works",
    content_type="learning",
    distribution_type="short_form",
    language="en",
    summary_enabled=False,
)

business_brief = VideoJobRequest(
    topic="Quarterly operating performance",
    content_type="business_report",
    distribution_type="long_form",
    language="en",
    source_notes=(
        "Use only supplied KPI periods and units. "
        "Do not infer missing values or causality."
    ),
)
```

### Python: thư mục nguồn local

```python
from leo_video_creator import VideoJobRequest, open_creator

request = VideoJobRequest.from_directory(
    "sample/input1",
    topic="What the supplied evidence says",
    content_type="business_report",
    distribution_type="short_form",
    language="vi",
    source_notes="Preserve percentages and distinguish net points from percentages.",
)

with open_creator() as creator:
    result = creator.run(request)
```

`from_directory` nạp file ảnh được hỗ trợ và sắp theo tên file để tạo manifest index xác định.
Narration planner có thể ánh xạ bằng chứng theo nghĩa sang các index theo thứ tự hợp lệ, nhưng mọi ảnh
được dùng đúng một lần.

## Tham chiếu trường yêu cầu

| Trường | Kiểu | Mặc định | Ảnh hưởng |
|---|---|---|---|
| `topic` | `str` | Bắt buộc | Chủ đề lời thoại giải thích. |
| `images` | `tuple[VideoInput, ...]` | `()` | Upload ảnh trong bộ nhớ; tên duy nhất và extension được hỗ trợ. |
| `keywords` | `tuple[str, ...]` | `()` | Thuật ngữ ưu tiên nội dung; không phải bằng chứng độc lập. |
| `content_type` | enum | `learning` | Chọn chiến lược biên tập và prompt theo loại nội dung. |
| `distribution_type` | enum | `long_form` | Chọn pacing, giới hạn biên tập, runtime, câu và mật độ chữ. |
| `summary_enabled` | `bool` | `true` | Tạo bốn cảnh key takeaways; CLI dùng `--no-summary` để tắt. |
| `language` | `str` | `vi` | Ngôn ngữ lời thoại, summary và cảnh; `vn` thành `vi`. |
| `source_notes` | `str` | `""` | Ngữ cảnh, fact, ràng buộc và cảnh báo ưu tiên của người dùng. |
| `voice` | `str \| null` | `null` | Override giọng TTS phù hợp provider; bỏ qua dùng giọng cấu hình. |
| `source_metadata` | `SourceMetadata` | Mẫu mặc định | Author, contact, website, closing title/CTA và music mặc định. |
| `music` | `VideoInput \| null` | `null` | Nhạc nền upload; nếu không có, source metadata có thể cung cấp file. |
| `provider` | enum hoặc `null` | `null` | Override language/vision: `google`, `openai`, `anthropic`, `openrouter`. |
| `tts_provider` | enum hoặc `null` | `null` | Override speech: `google`, `openai`, `openrouter`. |
| `revision` | `str` | `""` | Đổi job ID xác định mà không đổi byte nguồn. |

`revision`, trường request, generation settings ảnh hưởng bởi provider, source metadata, input hash và
`PIPELINE_VERSION` tham gia job identity. Secret vận hành và cài đặt concurrency không tham gia.

Xem [Architecture](architecture.md) cho kiến trúc pipeline. Xem [Developer Notes](developer-notes.md)
cho CLI, API, provider, storage và triển khai.
