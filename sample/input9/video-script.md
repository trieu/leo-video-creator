# Attention Is All You Need: hiểu Transformer trong một phút

> Theo dõi kênh để học tiếp toán học đằng sau AI.

## Topic

Vì sao kiến trúc Transformer và cơ chế Self-Attention thay đổi trí tuệ nhân tạo?

## Keywords

Transformer · Self-Attention · Large Language Model

## Source notes

Vaswani và cộng sự (2017), Attention Is All You Need, arXiv:1706.03762.

## Settings

| Setting | Value |
|---|---|
| Author | Trieu |
| Website | `https://leocdp.com` |
| Input dir | . |
| Output | output/video.mp4 |
| Language | vi |
| Content type | learning |
| Distribution type | short_form |
| Summary enabled | no |

## Scenes

<!--
One "### Scene N: Title" block per scene, numbered 1, 2, 3...
"#### Narration" is required and is spoken as written.
Field table (all optional): Purpose (hook|explain|example|contrast|recap|action),
Image (file name in Input dir), Duration (minimum seconds), Highlight,
Motion (zoom_in|zoom_out|pan_left|pan_right|static), Emphasis (up to 3, split by ·).
"Visual direction" is a note for the visuals. "Visual image" contains one
Markdown image from Input dir. "Caption" is shown on screen.
Comments like this one are ignored.
-->

### Scene 1: Cuộc cách mạng bắt đầu từ đâu?

| Field | Value |
|---|---|
| Purpose | hook |
| Duration | 6 |
| Highlight | Năm 2017 |
| Emphasis | Transformer |

#### Visual direction

Mạng neural phát sáng, tiêu đề bài báo hiện dần.

#### Caption

Một bài báo, tám tác giả

#### Narration

Kiến trúc nào đứng sau phần lớn AI tạo sinh ngày nay? Câu trả lời là Transformer, được giới thiệu vào năm 2017.

### Scene 2: Self-Attention

| Field | Value |
|---|---|
| Purpose | explain |
| Highlight | Query · Key · Value |
| Emphasis | Query · Key · Value |

#### Visual image

![transformer](info-transformer.png)

#### Caption

Mỗi từ nhìn vào các từ liên quan

#### Narration

Self-Attention cho phép mỗi từ xem xét các từ khác trong câu. Nhờ đó, mô hình hiểu nghĩa của từ theo ngữ cảnh.

### Scene 3: Điều cần nhớ

| Field | Value |
|---|---|
| Purpose | recap |
| Highlight | Attention không phải phép màu |

#### Caption

Đại số tuyến tính và xác suất

#### Narration

Đằng sau sự thông minh đó là đại số tuyến tính và xác suất. Hiểu được toán học, bạn sẽ hiểu được AI.