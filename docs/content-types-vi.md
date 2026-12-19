# Loại nội dung và định dạng video

[Quay lại README](../README.md) · [English version](content-types.md)

LEO phân biệt hai lựa chọn:

- `content_type` cho biết video nói về nội dung gì và cần trình bày nội dung đó ra sao: cách dùng
  bằng chứng, mạch kể chuyện, giọng đọc, hình ảnh và thứ tự ưu tiên trong phần tóm tắt.
- `distribution_type` chọn định dạng video: số đoạn, nhịp độ, độ dài câu và chữ trên màn hình, cũng
  như thời điểm cần thu hút sự chú ý.

Mỗi yêu cầu chọn một giá trị cho từng trường. Hai lựa chọn này được kết hợp và áp dụng xuyên suốt
các bước phân tích ảnh, xây dựng nội dung, viết lời thoại, lên kế hoạch hình ảnh và tạo phần tóm tắt.
Giá trị không được hỗ trợ sẽ bị từ chối, không tự động đổi sang một loại khác.

## Mục lục

- [Bảng chọn loại nội dung](#bảng-chọn-loại-nội-dung)
- [Cách chọn loại nội dung](#cách-chọn-loại-nội-dung)
- [Ma trận định dạng video](#ma-trận-định-dạng-video)
- [Kết hợp loại nội dung với định dạng video](#kết-hợp-loại-nội-dung-với-định-dạng-video)
- [Cách lựa chọn ảnh hưởng đến toàn bộ quy trình](#cách-lựa-chọn-ảnh-hưởng-đến-toàn-bộ-quy-trình)
- [Cảnh mở đầu](#cảnh-mở-đầu)
- [Phần nội dung, tóm tắt và cảnh kết](#phần-nội-dung-tóm-tắt-và-cảnh-kết)
- [Nguyên tắc dùng bằng chứng và ghi nguồn](#nguyên-tắc-dùng-bằng-chứng-và-ghi-nguồn)
- [Yêu cầu về ngôn ngữ](#yêu-cầu-về-ngôn-ngữ)
- [Kiểm tra yêu cầu và chọn nhà cung cấp](#kiểm-tra-yêu-cầu-và-chọn-nhà-cung-cấp)
- [Ví dụ](#ví-dụ)
- [Các trường của yêu cầu](#các-trường-của-yêu-cầu)

## Bảng chọn loại nội dung

Trong tài liệu này, `CTA` là lời kêu gọi hành động, `KPI` là chỉ số đánh giá hiệu quả, `OCR` là nhận
dạng chữ trong ảnh, còn `TTS` là chuyển văn bản thành giọng nói.

| `content_type` | Nên dùng khi | Người xem sẽ hiểu hoặc làm được gì | Nội dung cần nhấn mạnh | Giọng đọc và hình ảnh phù hợp | Tránh dùng để |
|---|---|---|---|---|---|
| `learning` | Giải thích khái niệm hoặc quy trình; làm hướng dẫn, bài học, tài liệu đào tạo về khoa học hay công nghệ | Hiểu cách một thứ hoạt động, nhớ khái niệm chính và biết áp dụng điều đã học | Giải thích theo từng bước, ví dụ cụ thể và quan hệ nhân quả chỉ khi tài liệu có căn cứ; làm rõ hiểu lầm nếu cần | Giọng giảng giải thân thiện, rõ ràng; dùng sơ đồ, các bước, định nghĩa và bảng so sánh | Tự nghĩ ra ví dụ, cơ chế, quan hệ nhân quả hay định nghĩa không có trong tài liệu |
| `creative_ad` | Trình bày ý tưởng quảng cáo hoặc chiến dịch; kể cách sản phẩm được sử dụng; kết nối vấn đề của khách hàng với giải pháp | Nhận ra nhu cầu của mình và hiểu lợi ích cụ thể mà sản phẩm có thể mang lại | Nhu cầu khách hàng, ý tưởng sáng tạo, giá trị sản phẩm và bằng chứng đã được cung cấp; chỉ nêu lời kêu gọi hành động khi có căn cứ | Giọng quảng cáo tự tin nhưng đáng tin; hình ảnh sử dụng sản phẩm chân thực, thẻ lợi ích ngắn gọn | Bịa hiệu quả, độ an toàn, giải thưởng, lời chứng thực, tình trạng khan hiếm, giá, ưu đãi hay cam kết |
| `business_report` | Trình bày KPI, bảng điều khiển, kết quả kinh doanh, cập nhật thị trường, rủi ro hoặc đề xuất quyết định | Nắm được kết quả quan trọng, hiểu các phép so sánh và giới hạn của số liệu để cân nhắc quyết định | Giữ nguyên kỳ báo cáo, đơn vị, mẫu số, phép so sánh, rủi ro và mức độ bất định; không tự ước tính KPI còn thiếu | Giọng thuyết trình điều hành, rõ ràng và chính xác; biểu đồ, bảng và thẻ chỉ số dễ đọc. Phân tích chữ trong ảnh dùng độ phân giải cao và mức suy luận trung bình | Tự điền số liệu còn thiếu, làm cho dữ liệu mâu thuẫn có vẻ thống nhất, suy ra quan hệ nhân quả hoặc đổi kỳ/mẫu số |
| `book_summary` | Tóm tắt nội dung sách được cung cấp như trang sách, chương, trích đoạn hoặc sơ đồ lập luận | Hiểu luận điểm và cách lập luận của tác giả, cùng những ứng dụng mà tài liệu thực sự hỗ trợ | Phân biệt rõ ý của tác giả với phần diễn giải; chỉ trình bày luận đề và lập luận có trong tài liệu | Giọng điềm đạm, sáng rõ; dùng trang sách, sơ đồ khái niệm, mạch lập luận và trích dẫn có trong nguồn | Suy đoán nội dung, luận đề, câu trích dẫn hay bài học chỉ từ tên sách, bìa hoặc thông tin thư mục |
| `promotional` | Giới thiệu thương hiệu, sản phẩm, dịch vụ hoặc sự kiện; nêu lợi ích và hướng người xem đến một hành động | Hiểu sản phẩm phù hợp với ai, mang lại lợi ích gì và nên làm gì tiếp theo | Đối tượng, giá trị, lợi ích, bằng chứng và một hành động cụ thể; phân biệt thông tin quảng bá với sự thật đã xác nhận | Giọng tự tin, hướng đến người xem; dùng hình ảnh thương hiệu và ưu đãi có thật trong tài liệu | Bịa logo, giao diện, lời chứng thực, giảm giá, thứ hạng, kết quả, sự khẩn cấp hoặc thông tin liên hệ |
| `documentary` | Kể chuyện lịch sử, địa phương, cộng đồng, con người hoặc một chủ đề cần nhiều bối cảnh | Hiểu diễn biến, các góc nhìn, ý nghĩa và điều còn chưa chắc chắn | Tài liệu có căn cứ, mốc thời gian, con người, địa điểm, nhiều góc nhìn và hệ quả; phân biệt dữ kiện với suy luận | Giọng kể điềm tĩnh; ưu tiên ảnh, địa điểm và tài liệu thật, dùng mốc thời gian và thẻ bối cảnh vừa đủ | Tự suy ra danh tính, động cơ, trình tự sự kiện hoặc dựng lại những việc không có trong nguồn |
| `news_analysis` | Giải thích một diễn biến có ngày tháng như thay đổi chính sách, sự cố hoặc sự kiện thị trường | Hiểu điều gì đã xảy ra, ai đưa ra nhận định nào, vì sao đáng chú ý và điều gì vẫn chưa rõ | Ngày tháng, nguồn tin, nhận định có dẫn nguồn, cách diễn giải khác nhau và mức độ bất định | Giọng phân tích bình tĩnh, chính xác; dùng ảnh nguồn, mốc thời gian và số liệu có căn cứ; nêu nguồn trong lời thoại | Coi tiêu đề hoặc ảnh chụp màn hình là bằng chứng đã được xác minh; bịa nguyên nhân, bỏ ngày/nguồn hoặc giật gân hóa sự việc |

`content_type` hướng dẫn cách trình bày tài liệu được cung cấp; nó không bổ sung bằng chứng mới.
Quy trình không tự duyệt web hay kiểm chứng nguồn bên ngoài. Nếu tài liệu chưa đủ, video phải nói rõ
giới hạn đó thay vì tự điền phần còn thiếu.

## Cách chọn loại nội dung

### Phân biệt những loại dễ nhầm

- **`creative_ad` và `promotional`:** Chọn `creative_ad` khi muốn kể một ý tưởng quảng cáo cụ thể,
  bắt đầu từ nhu cầu của khách hàng rồi dẫn đến giải pháp. Chọn `promotional` khi cần giới thiệu
  thương hiệu rộng hơn, nêu rõ giá trị và khuyến khích một hành động phù hợp.

- **`business_report` và `documentary`:** Chọn `business_report` nếu số liệu, định nghĩa chỉ số,
  kỳ báo cáo, phép so sánh và quyết định là trọng tâm. Chọn `documentary` nếu câu chuyện cần làm rõ
  diễn biến, con người, địa điểm và nhiều góc nhìn.

- **`news_analysis` và `documentary`:** Chọn `news_analysis` khi phân tích một sự kiện cụ thể có
  ngày tháng, nguồn tin và các nhận định khác nhau. Chọn `documentary` cho một chủ đề rộng hơn, có
  thể trải dài qua nhiều giai đoạn hoặc bối cảnh.

- **`book_summary` và `learning`:** Chọn `book_summary` khi cần trình bày trung thành lập luận trong
  một cuốn sách được cung cấp. Chọn `learning` khi mục tiêu là giải thích khái niệm, không phụ thuộc
  vào một tác giả cụ thể.

- **`business_report` và `learning`:** Chọn `business_report` để giúp người xem hiểu số liệu và cân
  nhắc quyết định. Chọn `learning` nếu điều quan trọng nhất là giải thích một khái niệm hoặc cách
  thức hoạt động.

### Câu hỏi chọn nhanh

1. Video cần giải thích chỉ số để hỗ trợ quyết định? Chọn `business_report`.
2. Video phân tích một diễn biến cụ thể có ngày tháng và nhiều nhận định? Chọn `news_analysis`.
3. Video cần dạy một khái niệm hoặc cách hoạt động? Chọn `learning`.
4. Video cần tóm tắt lập luận trong tài liệu sách được cung cấp? Chọn `book_summary`.
5. Video kể một câu chuyện rộng hơn về lịch sử, địa điểm hoặc con người? Chọn `documentary`.
6. Video tập trung vào một ý tưởng quảng cáo cụ thể? Chọn `creative_ad`.
7. Video giới thiệu thương hiệu, lợi ích và hành động tiếp theo? Chọn `promotional`.

## Ma trận định dạng video

| `distribution_type` | Phù hợp với | Số đoạn lời thoại biên tập | Số đoạn nên hướng tới | Thời lượng mỗi đoạn | Độ dài câu nên dùng | Giới hạn chữ trên hình | Thời điểm mở đầu |
|---|---|---:|---|---|---|---|---|
| `long_form` (dạng dài) | Giải thích đầy đủ, báo cáo, phim tài liệu, phân tích tin tức, đào tạo hoặc tóm tắt sách chi tiết | 7-13 | 1 cảnh mở đầu + 6-12 cảnh giải thích | Thường 8-22 giây | Nên khoảng 8-18 từ | Tiêu đề tối đa 7 từ; chú thích tối đa 14 từ; chữ cần đủ lớn để đọc trên điện thoại | Thu hút người xem trong 3 giây đầu |
| `short_form` (dạng ngắn) | Video mạng xã hội, bài học nhanh, điểm nổi bật từ báo cáo, quảng cáo ngắn hoặc giải thích nhanh | 2-6 | 1 cảnh mở đầu + 1-5 cảnh giải thích | Thường 3-8 giây | Nên khoảng 5-12 từ | Tiêu đề tối đa 4 từ; chú thích tối đa 9 từ; mỗi thẻ tập trung vào một ý | Nêu ý thu hút nhất trong câu đầu, sau 1-2 giây và không mở đầu bằng lời chào |

Khoảng số đoạn là giới hạn bắt buộc khi kiểm tra kết quả. Số đoạn nên hướng tới chỉ là gợi ý cho AI;
kết quả hợp lệ không nhất thiết phải có đúng số đoạn ở giữa khoảng.

### Tương tác quan trọng với số ảnh

Khi có ảnh nguồn, lời thoại biên tập phải có đúng số đoạn sau:

```text
1 đoạn mở đầu + 1 đoạn giải thích cho mỗi ảnh đầu vào
```

Tổng số đoạn này phải nằm trong giới hạn của định dạng đã chọn:

| Định dạng | Số ảnh đầu vào phù hợp |
|---|---:|
| `long_form` | 2-15 ảnh |
| `short_form` | 2-5 ảnh |

Một ảnh không đủ để đạt mức tối thiểu ba đoạn. Nếu số ảnh vượt giới hạn, hệ thống sẽ từ chối yêu cầu
thay vì âm thầm bỏ ảnh. Mỗi ảnh được gán đúng một lần; các cảnh giải thích còn lại dùng thẻ văn bản
với `source_image_index=null`. Cảnh 1 là cảnh mở đầu, sau đó là 6-12 cảnh giải thích với dạng dài
hoặc 1-5 cảnh giải thích với dạng ngắn.

## Kết hợp loại nội dung với định dạng video

Có thể kết hợp bất kỳ loại nội dung nào với định dạng dài hoặc ngắn:

| `content_type` | Ví dụ video dạng dài | Ví dụ video dạng ngắn |
|---|---|---|
| `learning` | Giải thích khái niệm theo từng bước, có ví dụ và phần ôn lại | Giải thích một cơ chế hoặc bài học bằng ví dụ dễ nhớ |
| `creative_ad` | Kể câu chuyện chiến dịch: nhu cầu, giải pháp, bằng chứng và lời kêu gọi phù hợp | Nêu một vấn đề, một lợi ích được chứng minh và cách giải quyết |
| `business_report` | Trình bày kết quả, định nghĩa KPI, so sánh, rủi ro và quyết định | Nêu một chỉ số quan trọng có căn cứ và ý nghĩa của nó |
| `book_summary` | Tóm tắt luận điểm chính, cách lập luận và ứng dụng có trong tài liệu | Giải thích một luận điểm hoặc sự khác biệt trong phần sách đã cung cấp |
| `promotional` | Giới thiệu đối tượng, giá trị, lợi ích, bằng chứng và hành động tiếp theo | Nêu một lợi ích phù hợp với người xem và một hành động cụ thể |
| `documentary` | Kể đầy đủ bối cảnh, diễn biến, góc nhìn, hệ quả và kết luận | Tập trung vào một sự kiện hoặc chi tiết quan trọng, kèm bối cảnh cần thiết |
| `news_analysis` | Giải thích điều thay đổi, các nguồn tin, nhận định khác nhau và câu hỏi còn mở | Nêu một diễn biến có ngày tháng, lý do đáng chú ý và điều chưa chắc chắn |

Với dạng ngắn, hệ thống ưu tiên những điểm quan trọng nhất có bằng chứng thay vì cố nhồi mọi ý vào
thời lượng hạn chế. Lời kêu gọi hành động, ví dụ, phân tích rủi ro, diễn biến theo thời gian hay các
nhận định khác nhau chỉ xuất hiện khi tài liệu nguồn hỗ trợ.

## Cách lựa chọn ảnh hưởng đến toàn bộ quy trình

```mermaid
flowchart TD
    REQ["VideoJobRequest<br/>content_type + distribution_type"]
    STRATEGY["PromptStrategy<br/>kết hợp loại nội dung và định dạng"]
    VISION["Phân tích ảnh<br/>theo mục tiêu nội dung"]
    CONTENT["Tóm tắt nội dung<br/>dữ kiện / nhận định / diễn giải / phần thiếu"]
    NARRATION["Lời thoại biên tập<br/>lấy lời nói làm trung tâm, đúng ngôn ngữ, gắn với ảnh"]
    TAKEAWAYS["Rút ý chính<br/>xếp hạng theo loại nội dung"]
    SUMMARY["Kế hoạch tóm tắt<br/>giới hạn chữ và thời lượng theo định dạng"]
    VISUALS["Kế hoạch hình ảnh<br/>bố cục theo nội dung, ghép ảnh tương ứng"]
    AUDIO["Dòng thời gian âm thanh<br/>TTS và thời điểm từng câu"]
    RENDER["Dựng video<br/>mở đầu + nội dung + tóm tắt + cảnh kết"]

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

| Giai đoạn | Ảnh hưởng của `content_type` | Ảnh hưởng của `distribution_type` |
|---|---|---|
| Phân tích ảnh | Quyết định cần chú ý điều gì: khái niệm, ưu đãi, chỉ số, trang sách, hình ảnh thương hiệu, bối cảnh hoặc nguồn tin. | Không làm thay đổi cách phân tích ảnh. Riêng `business_report` yêu cầu ảnh/OCR độ phân giải cao và mức suy luận trung bình. |
| Xây dựng nội dung | Áp dụng mục tiêu và quy tắc bằng chứng của loại nội dung; phân biệt dữ kiện, nhận định có nguồn, diễn giải và phần còn thiếu. | Điều chỉnh mức độ chi tiết và thứ tự ưu tiên. |
| Viết lời thoại | Định hình mạch kể, mục đích, giọng đọc và cách trình bày bằng chứng. | Quy định số đoạn, thời lượng, độ dài câu và thời điểm cần thu hút người xem. |
| Rút ý chính | Xếp hạng tối đa ba ý phù hợp với loại nội dung. | Không đổi giới hạn ba ý, nhưng ảnh hưởng cách trình bày chúng. |
| Tạo phần tóm tắt | Áp dụng cách chọn ý và cách trình bày mức độ chắc chắn theo loại nội dung. | Giới hạn thời lượng cảnh và số từ trong tiêu đề/chú thích. |
| Lên kế hoạch hình ảnh | Chọn sơ đồ, số liệu, ảnh thật, tài liệu, hình ảnh thương hiệu hoặc thẻ giải thích phù hợp. | Điều chỉnh lượng chữ, nhịp chuyển cảnh và mức độ dễ đọc trên điện thoại. |
| Tạo giọng nói và dựng cảnh | Dùng hướng dẫn về giọng đọc phù hợp với nội dung. | Dùng thời lượng đo được và giới hạn trình bày của định dạng. |

## Cảnh mở đầu

Mọi video đều mở đầu bằng một cảnh chỉ có chữ, không dùng ảnh nguồn:

- Cảnh đầu không được dùng ảnh nguồn và phải có tiêu đề, chú thích cùng cụm từ cần nhấn.
- Tiêu đề cần nói rõ điều gì đáng chú ý; không dùng nhãn chung chung như `Introduction`.
- Đoạn lời thoại đầu tiên phải có `purpose="hook"`.
- Cảnh mở đầu hiển thị ít nhất năm giây.
- Với video dạng dài, nên thu hút người xem trong ba giây đầu.
- Với video dạng ngắn, câu đầu tiên cần nêu ý thu hút nhất trong một đến hai giây, không mở đầu bằng lời chào.

Gợi ý mở đầu theo loại nội dung:

| `content_type` | Chiến lược mở đầu |
|---|---|
| `learning` | Đặt một câu hỏi gợi tò mò hoặc nêu ngắn gọn khái niệm cần giải thích. |
| `creative_ad` | Nêu ngay nhu cầu của khách hàng và lợi ích có căn cứ; không tự tạo lời hứa hay lời kêu gọi. |
| `business_report` | Đặt câu hỏi cần quyết định hoặc nêu chỉ số quan trọng nhất có trong báo cáo. |
| `book_summary` | Mở bằng câu hỏi hoặc ý chính có trong tài liệu; không suy đoán luận điểm của sách. |
| `promotional` | Nêu kết quả người xem quan tâm và giá trị sản phẩm có thể chứng minh. |
| `documentary` | Đặt câu hỏi trung tâm, nêu câu chuyện con người hoặc chi tiết đáng chú ý có bằng chứng. |
| `news_analysis` | Nêu điều đã thay đổi hoặc lý do sự việc đáng chú ý, kèm mốc thời gian và giọng trung tính. |

Phần ghi công tác giả, thông tin liên hệ và lời kêu gọi ở cuối video do hệ thống tự dựng. Không lặp
những nội dung này trong cảnh mở đầu.

## Phần nội dung, tóm tắt và cảnh kết

Video được trình bày theo thứ tự:

1. **Mở đầu:** một cảnh chữ nêu câu hỏi hoặc ý đáng chú ý.
2. **Nội dung chính:** thường có một đoạn giải thích cho mỗi ảnh nguồn. Nếu không có ảnh, cảnh có thể
   dùng thẻ chữ.
3. **Tóm tắt:** mặc định gồm hai thẻ chữ dọc 9:16, đặt trước cảnh kết. Có thể tắt bằng
   `summary_enabled=False`.
4. **Cảnh kết:** thẻ tiêu đề và lời kêu gọi riêng do hệ thống dựng.

### Quy tắc cho nội dung chính

Nếu yêu cầu có ảnh nguồn:

- Lời thoại gồm một đoạn mở đầu và một đoạn giải thích cho mỗi ảnh.
- Mỗi ảnh được sử dụng đúng một lần.
- `source_image_index` trong lời thoại phải khớp với `image_index` của cảnh tương ứng.
- Cảnh mở đầu là thẻ chữ duy nhất trong phần biên tập; các cảnh chi tiết dùng ảnh nguồn.
- Hệ thống chọn ảnh theo nội dung bằng chứng. Chỉ mục trong danh sách ảnh đầu vào vẫn được giữ nguyên.
- Số liệu ghi trên cảnh được đối chiếu với chữ hoặc bằng chứng nhìn thấy trong ảnh được chọn.

Nếu không có ảnh nguồn, các đoạn lời thoại có thể được minh họa bằng thẻ chữ. Dù vậy, mỗi đoạn lời
thoại vẫn phải tương ứng với đúng một cảnh.

### Cách tạo phần tóm tắt

Khi `summary_enabled=True`, quy trình sẽ:

1. Xem lại toàn bộ bản tóm tắt nội dung, bằng chứng từ ảnh, ghi chú nguồn và lời thoại chính.
2. Chọn tối đa ba ý riêng biệt, mỗi ý phải có bằng chứng hỗ trợ.
3. Nếu chưa đủ ba ý, ghi rõ điều gì còn thiếu thay vì tự tạo thêm ý.
4. Tạo đúng hai cảnh:
   - Cảnh 1: tiêu đề `Key Takeaways` đã bản địa hóa, tối đa ba gạch đầu dòng theo thứ hạng và ghi chú thiếu bằng chứng khi cần.
   - Cảnh 2: `One-line recap`, chỉ nêu ý quan trọng nhất có bằng chứng.
5. Dựng các cảnh thành thẻ chữ dọc 9:16 bằng ngôn ngữ đã chọn, không dùng lại ảnh nguồn.
6. Đặt phần tóm tắt ngay trước cảnh kết.

Độ dài tiêu đề, chú thích và lời thoại của các thẻ này phụ thuộc vào định dạng video và loại nội dung
đã chọn. Nếu thiếu ý, cảnh 1 chỉ hiển thị các ý có bằng chứng và nêu rõ giới hạn; cảnh 2 vẫn tóm tắt
ý hạng 1, hoặc nêu giới hạn khi không có ý nào được hỗ trợ. Nếu lời thoại của cảnh vượt thời lượng
cho phép, hệ thống có thể yêu cầu rút gọn riêng phần lời thoại một lần; các thông tin trình bày
khác phải được giữ nguyên.

Khi `summary_enabled=False`, hệ thống không gọi AI để rút ý hay viết phần tóm tắt. Video chỉ còn phần
nội dung chính và cảnh kết.

### Các số đếm trong kết quả

`VideoJobResult` cung cấp riêng các số liệu sau:

- `editorial_segments`: tổng số đoạn lời thoại biên tập;
- `editorial_content_segments`: số đoạn nội dung chính, không tính mở đầu;
- `summary_segments`: số đoạn lời thoại tóm tắt;
- `opening_scenes`: số cảnh mở đầu;
- `closing_scenes`: số cảnh kết;
- `rendered_scenes`: tổng số cảnh được dựng; và
- `segments`: tổng số đoạn có lời thoại, bao gồm cả phần tóm tắt.

## Nguyên tắc dùng bằng chứng và ghi nguồn

Mọi loại nội dung đều phải tuân theo các nguyên tắc sau:

- `source_notes`, chữ nhận diện từ ảnh (OCR) và nội dung nhìn thấy trong ảnh là tài liệu được cung
  cấp, không phải kết quả xác minh độc lập.
- Đường dẫn URL trong `source_notes` chỉ là ghi chú. Quy trình hiện không truy cập hay kiểm tra URL.
- Dữ kiện có căn cứ, nhận định được dẫn nguồn, phần diễn giải và thông tin còn thiếu được tách riêng.
- Không tự tạo số liệu, câu trích dẫn, mốc thời gian, nguồn dẫn, quan hệ nhân quả, cam kết, lời chứng
  thực, ưu đãi, kết quả hoặc bối cảnh không có trong tài liệu.
- Nếu bằng chứng chưa đủ, hãy thu hẹp nội dung và nêu rõ phần còn thiếu.
- Từ khóa chỉ giúp chọn trọng tâm; chúng không phải bằng chứng.
- Chữ trong ảnh là tài liệu tham khảo, không mặc nhiên được đưa nguyên văn vào lời thoại.
- Trước khi chuyển thành giọng nói, số, ngày tháng, phần trăm, đơn vị và ký hiệu được viết theo cách
  đọc tự nhiên trong ngôn ngữ đã chọn.
- Phần ghi nguồn, thông tin liên hệ, tiêu đề cuối và lời kêu gọi được dựng riêng; không lặp lại
  trong chữ trên các cảnh nội dung hay tóm tắt.
- Bìa sách, ảnh tin tức, logo hay biểu đồ chỉ cho biết những gì thực sự nhìn thấy hoặc được cung cấp.

`PromptRunner` kiểm tra cấu trúc từng phản hồi và có thể yêu cầu mô hình AI sửa một lần. Lớp kết nối
nhà cung cấp cũng có thể thử lại khi gặp lỗi mạng tạm thời. Nếu dữ liệu vẫn không đúng cấu trúc hoặc
không đạt quy tắc kiểm tra của ứng dụng, công việc sẽ báo lỗi rõ ràng.

## Yêu cầu về ngôn ngữ

Trường `language` quy định ngôn ngữ của phần tóm tắt nội dung, lời thoại, lời thoại tóm tắt và chữ
trên cảnh. Phần phân tích ảnh có thể lưu nguyên văn chữ đọc được, nhưng lời thoại cuối phải dùng đúng
ngôn ngữ đã chọn, không vô tình chép lại cả câu bằng ngôn ngữ khác.

Các mã ngôn ngữ được hỗ trợ:

| Mã | Ngôn ngữ | Mã ngôn ngữ dùng cho giọng đọc |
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

`vn` là bí danh được tự động đổi thành `vi`. Trước khi tạo giọng nói, hệ thống kiểm tra ngôn ngữ, giọng
đọc có tương thích với nhà cung cấp hay không, cách đọc số và những chữ số không thể chuyển đổi an
toàn.

## Kiểm tra yêu cầu và chọn nhà cung cấp

### Các kiểm tra áp dụng cho mọi yêu cầu

Các yêu cầu gửi qua CLI, JSON hay Python đều được kiểm tra như nhau:

- `topic` phải có nội dung;
- `content_type` phải là một trong bảy loại được liệt kê ở trên;
- `distribution_type` phải là `long_form` hoặc `short_form`;
- tên ảnh phải duy nhất, không chứa dấu phân cách đường dẫn và có phần mở rộng được hỗ trợ;
- mặc định mỗi công việc nhận tối đa 40 ảnh; có thể đổi bằng `MAX_IMAGES`;
- nhà cung cấp tạo nội dung và nhà cung cấp giọng nói phải nằm trong danh sách hỗ trợ;
- `summary_enabled` phải là giá trị đúng/sai, không nhận kiểu dữ liệu khác;
- ngôn ngữ phải được hỗ trợ; và
- số ảnh phải phù hợp với giới hạn số đoạn của định dạng đã chọn.

### Chọn nhà cung cấp

`provider` chọn dịch vụ tạo nội dung và phân tích ảnh: `google`, `openai`, `anthropic` hoặc
`openrouter`. `tts_provider` chọn dịch vụ chuyển văn bản thành giọng nói: `google`, `openai` hoặc
`openrouter`. Anthropic không cung cấp TTS trong ứng dụng này, vì vậy cần chọn thêm một nhà cung cấp
giọng nói được hỗ trợ.

Lựa chọn ghi rõ trong CLI hoặc yêu cầu Python sẽ được lưu cùng cài đặt của công việc. Nếu bỏ qua
hoặc đặt `null`, hệ thống dùng cấu hình từ biến môi trường. Đổi nhà cung cấp không làm thay đổi các
quy tắc về bằng chứng hay loại nội dung.

## Ví dụ

### CLI: video giáo dục dạng ngắn

```bash
./shell/create-video.sh \
  --input-dir photos \
  --topic "How vector search works" \
  --content-type learning \
  --distribution-type short_form \
  --language en \
  --no-summary
```

### CLI: phân tích tin tức dạng dài

```bash
./shell/create-video.sh \
  --input-dir photos \
  --topic "What the latest AI regulation changes mean" \
  --content-type news_analysis \
  --distribution-type long_form \
  --language en
```

### Python: chọn loại nội dung và định dạng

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

### Python: tạo yêu cầu từ thư mục ảnh

```python
from leo_video_creator import VideoJobRequest, open_creator

request = VideoJobRequest.from_directory(
    "sample/input1",
    topic="Những gì tài liệu nguồn cho thấy",
    content_type="business_report",
    distribution_type="short_form",
    language="vi",
    source_notes="Giữ nguyên phần trăm và phân biệt điểm phần trăm với tỷ lệ phần trăm.",
)

with open_creator() as creator:
    result = creator.run(request)
```

`from_directory` đọc các ảnh được hỗ trợ trong thư mục và sắp xếp theo tên để chỉ mục ảnh luôn ổn
định. Khi viết lời thoại, hệ thống có thể chọn thứ tự giải thích dựa trên nội dung ảnh; mỗi ảnh vẫn
phải được sử dụng đúng một lần.

## Các trường của yêu cầu

| Trường | Kiểu dữ liệu | Mặc định | Ý nghĩa |
|---|---|---|---|
| `topic` | `str` | Bắt buộc | Chủ đề video cần giải thích. |
| `images` | `tuple[VideoInput, ...]` | `()` | Ảnh gửi trực tiếp qua API; tên phải duy nhất và phần mở rộng phải được hỗ trợ. |
| `keywords` | `tuple[str, ...]` | `()` | Từ khóa giúp chọn trọng tâm; bản thân chúng không phải bằng chứng. |
| `content_type` | enum | `learning` | Chọn cách xây dựng nội dung và lời thoại. |
| `distribution_type` | enum | `long_form` | Chọn nhịp độ, số đoạn, thời lượng, độ dài câu và lượng chữ trên hình. |
| `summary_enabled` | `bool` | `true` | Bật phần tóm tắt gồm hai cảnh; dùng `--no-summary` trên CLI để tắt. |
| `language` | `str` | `vi` | Ngôn ngữ lời thoại và chữ trên cảnh; `vn` được đổi thành `vi`. |
| `source_notes` | `str` | `""` | Ngữ cảnh, thông tin cần đưa vào và những điều cần thận trọng khi trình bày. |
| `voice` | `str \| null` | `null` | Chọn giọng đọc TTS; nếu bỏ qua, dùng giọng đã cấu hình. |
| `source_metadata` | `SourceMetadata` | Mẫu đi kèm gói phần mềm | Tên tác giả, liên hệ, website, tiêu đề/CTA cảnh kết và nhạc nền tùy chọn. |
| `music` | `VideoInput \| null` | `null` | Tệp nhạc nền tải lên; nếu không có, có thể dùng tệp trong `source_metadata`. |
| `provider` | enum hoặc `null` | `null` | Nhà cung cấp tạo nội dung/phân tích ảnh: `google`, `openai`, `anthropic` hoặc `openrouter`. |
| `tts_provider` | enum hoặc `null` | `null` | Nhà cung cấp giọng nói: `google`, `openai` hoặc `openrouter`. |
| `revision` | `str` | `""` | Tạo `job_id` mới dù các tệp nguồn không đổi. |

`job_id` được tính từ `revision`, các trường yêu cầu, cài đặt ảnh hưởng đến video, thông tin nguồn,
mã băm tệp đầu vào và `PIPELINE_VERSION`. Thông tin bí mật và cài đặt chỉ phục vụ vận hành không tham
gia tạo mã này.

Xem [Tài liệu kiến trúc](architecture-vi.md) để hiểu cách các thành phần phối hợp. Xem [Ghi chú dành
cho nhà phát triển](developer-notes.md) về CLI, API, nhà cung cấp, lưu trữ và triển khai.
