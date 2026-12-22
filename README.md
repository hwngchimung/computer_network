# Xây dựng HTTP caching proxy bằng Python

Bài tập lớn Mạng máy tính, tầng ứng dụng. Mục tiêu là tự chạy một forward proxy HTTP, nhìn thấy cache trên hệ thống tệp và đo hai lợi ích khác nhau của cache. HIT tránh một lần kết nối đến máy chủ gốc. Xác thực thành công bằng 304 tránh tải lại nội dung nhưng vẫn cần một lượt hỏi đáp.

**Dùng khi lên lớp**  Đọc [kịch bản 5 phút](docs/DEMO-5-PHUT.md), mở sẵn [bản xem lại ngoại tuyến](XEM-LAI.html) và [lab.pcap](evidence/trace/lab.pcap). Thư mục [evidence](evidence/) chứa số liệu cố định để đưa vào báo cáo. Các lần chạy mới được tách vào `runs/`.

## 1. Chạy nhanh trên Linux hoặc WSL2

Cần Python 3.10 trở lên và curl. Mã Python chỉ dùng thư viện chuẩn. Chỉ cần tcpdump để tự bắt thêm gói. Có thể mở file đã bắt bằng Wireshark trên Windows. Trong WSL2, chạy cả curl, origin, proxy và tcpdump **trong cùng một bản phân phối** để cùng nhìn thấy giao diện `lo`.

Trên Ubuntu hoặc Debian, cài trước giờ học nếu còn thiếu công cụ.

```bash
sudo apt update
sudo apt install -y python3 curl tcpdump
```

Giải nén ZIP. Mở terminal trong thư mục có `proxy.py`, hoặc dùng lệnh sau nếu bạn đang ở thư mục cha.

```bash
cd HTTP-Cache-Python
python3 --version
curl --version
python3 demo.py --step
```

Bấm Enter để thực hiện từng lệnh curl. Chương trình tự chạy hai server, dùng một thư mục cache mới, ghi lại lệnh và kết quả rồi đóng cả hai server. Mỗi lần đều có thể bắt đầu bằng MISS mà không xóa dữ liệu cũ. Các lệnh sau chạy độc lập.

```bash
python3 demo.py --three                 # chỉ 3 GET của bài bắt gói
python3 demo.py                         # đầy đủ cả đổi phiên bản và no-store
python3 benchmark.py                    # 4 vòng, khoảng chờ 80 ms
python3 -m unittest -v test_proxy       # 18 kiểm thử
python3 verify.py                       # đối chiếu PCAP, cache, CSV và SVG có sẵn
```

Nếu cổng mặc định bận, chạy `python3 demo.py --step --origin-port 0 --proxy-port 0`. Hệ điều hành cấp hai cổng trống. Lấy số cổng in ở dòng đầu khi đổi bộ lọc. Khi trình diễn từng bước, thực hiện hai GET đầu cách nhau dưới 120 giây.

**Trên máy Windows của nhóm**  Nhấp đúp `DEMO.cmd` để chạy từng bước với cổng trống tự chọn. Trong PowerShell, chạy `.\DEMO.cmd auto`, `.\DEMO.cmd bench` hoặc `.\DEMO.cmd test`. Trình khởi chạy tìm Python trên máy rồi tìm bản Python kèm Codex nếu có. Không cần Node.js. Nếu chỉ cần chiếu lại minh chứng thì mở `XEM-LAI.html` sau khi giải nén, không cần máy chủ.

## 2. Chạy thủ công trong ba terminal Bash

Kết thúc `demo.py` trước. Mở ba terminal ở cùng thư mục. Terminal thứ nhất chạy origin, terminal thứ hai chạy proxy, terminal thứ ba đóng vai client.

**Terminal 1**

```bash
python3 origin_demo.py --port 8000 --delay-ms 80
```

**Terminal 2**

```bash
mkdir -p runs
CACHE=$(mktemp -d runs/manual-XXXXXX)
echo "$CACHE"
python3 proxy.py --port 8080 --origin-port 8000 --cache-dir "$CACHE"
```

**Terminal 3**

```bash
P=http://127.0.0.1:8080
O=http://127.0.0.1:8000
get() { curl -q -sS --noproxy "" -x "$P" -i "$@"; }
get "$O/article"
get "$O/article"
get -H 'Cache-Control: no-cache' "$O/article"
```

`-q` bỏ cấu hình cá nhân của curl, `-sS` ẩn thanh tiến trình và vẫn báo lỗi, `-x` chọn proxy, `-i` hiển thị cả header. `--noproxy ""` vô hiệu hóa danh sách bỏ qua proxy, kể cả khi biến NO_PROXY có localhost. Nếu không có X-Cache, hãy kiểm tra lại lệnh. Các header X-Cache và X-Origin-* do nhóm tự thêm để quan sát.

| Lượt | Server gốc | curl | Dữ liệu lấy từ đâu |
|---|---|---|---|
| 1. MISS | 200 và 38 B nội dung | 200, X-Cache MISS | Chưa có bản lưu, tải rồi ghi đĩa. |
| 2. HIT | Không có GET | 200, X-Origin-Status NONE | Bản lưu còn hạn, đọc body.bin. |
| 3. REVALIDATED | 304, 0 B nội dung | 200, X-Origin-Status 304 | Proxy xác thực thành công, cập nhật metadata và trả lại 38 B trên đĩa. |

Trong terminal 3 có thể xem bản ghi vừa tạo bằng `ls -l runs/manual-*/*/`. Để tiếp tục, giữ nguyên hai server và các biến trong terminal 3.

```bash
# Lấy ETag thực tế, giữ nguyên dấu ngoặc kép quanh giá trị.
TAG=$(get "$O/article" | awk 'tolower($1)=="etag:" {sub(/\r$/,"",$2); print $2; exit}')
get -H "If-None-Match: $TAG" "$O/article"

# Thay đổi dữ liệu ngay trên origin. GET kế tiếp buộc proxy kiểm tra lại.
curl -q -sS --noproxy '*' -i -X POST "$O/change"
get -H 'Cache-Control: no-cache' "$O/article"
get "$O/article"

# Không có ETag, max-age=0. Lượt sau dùng If-Modified-Since.
get "$O/time"
get "$O/time"

# Cả hai lần đều BYPASS, origin không cho lưu.
get "$O/secret"
get "$O/secret"
```

Khi **curl tự gửi If-None-Match**, proxy chuyển tiếp nguyên điều kiện và trả 304 trực tiếp cho curl nếu phù hợp. Đây là BYPASS. Trong lượt 3 phía trên, **proxy** thêm điều kiện khi kiểm tra bản lưu của mình. Hai tình huống có người sở hữu bản lưu khác nhau.

Dùng Ctrl+C ở hai terminal máy chủ để kết thúc. Chạy lại proxy với đúng `--cache-dir` để kiểm tra khả năng đọc sau khởi động lại. Không dùng chung thư mục giữa nhiều tiến trình proxy. Chạy `python3 proxy.py --no-cache` để bỏ qua đọc và ghi cache. Tùy chọn này khác với header `Cache-Control: no-cache`.

## 3. Bắt lại và đọc gói

Xem [hướng dẫn theo số frame](docs/WIRESHARK.md). Nếu tcpdump đã có quyền bắt gói trên lo, chạy lệnh sau.

```bash
python3 demo.py --three --capture
```

Nếu tcpdump cần quyền quản trị, mở terminal riêng cho lệnh bắt gói dưới đây. Chỉ tcpdump cần quyền đó. Đợi dòng `listening on lo`, chạy `python3 demo.py --three` ở terminal còn lại, đợi một giây rồi bấm Ctrl+C ở terminal bắt gói.

```bash
mkdir -p runs
TRACE=$(mktemp -d runs/trace-XXXXXX)
echo "$TRACE/lab.pcap"
sudo tcpdump -i lo -nn -s 0 -U -w - 'tcp port 8080 or tcp port 8000' > "$TRACE/lab.pcap"
```

Chỉ dùng bộ lọc này khi hai cổng thuộc bài lab. Không chạy benchmark trong thời gian bắt. Tệp đã nộp được tạo trên máy ảo chỉ có loopback.

## 4. Đo hiệu năng

```bash
python3 benchmark.py --rounds 4 --delay-ms 80
```

Lệnh in đường dẫn thư mục kết quả. Có thể đặt `--out` thành một thư mục **chưa tồn tại**. Mỗi lần tự sinh samples.csv, summary.csv, summary.json và benchmark.svg. Để vẽ lại biểu đồ từ số liệu, dùng `python3 chart.py đường_dẫn_đến_summary.json`.

Cả hai chế độ đều qua cùng proxy, cùng origin, cùng lịch GET tuần tự. Mỗi vòng có hai tài nguyên /a, /b kích thước 64 KiB, lịch A B A B A A B B A B, GET thứ sáu có no-cache. Bắt đầu mỗi vòng với cache trống, đảo thứ tự hai chế độ giữa các vòng. Client Python dùng kết nối mới và đo từ khi gọi request tới khi đọc xong body. Kết quả benchmark độc lập với ba GET /article trong file bắt gói.

| Chỉ số trên Alpine Linux | No Cache | Caching Proxy |
|---|---:|---:|
| Số GET của client | 40 | 40 |
| HIT cục bộ | 0 | 28 (70%) |
| Dùng lại sau 304 | 0 | 4 (10%) |
| MISS / BYPASS | 0 / 40 | 8 / 0 |
| GET đến origin | 40 | 12 |
| Trung bình (ms) | 183,34 | 113,01 |
| p50 (ms) | 175,20 | 79,23 |
| p95 (ms) | 220,60 | 238,12 |
| HTTP trả về từ origin (byte) | 2 632 280 | 527 324 |
| Riêng body từ origin (byte) | 2 621 440 | 524 288 |
| Body đến client (byte) | 2 621 440 | 2 621 440 |

[Biểu đồ PNG](evidence/benchmark/benchmark.png) và [dữ liệu từng GET](evidence/benchmark/samples.csv) dùng cùng một lần đo. [Ghi chú kỹ thuật](docs/KY-THUAT.md) giải thích cách tính, trường hợp biên và giới hạn.

## 5. Cấu trúc mã

| Tệp | Phần nên đọc trước khi bảo vệ |
|---|---|
| `proxy.py` | Handler.do_GET kiểm tra URL. Proxy.resolve quyết định HIT, MISS, BYPASS, REFRESH hoặc REVALIDATED. fetch gửi GET và Meter đếm byte. |
| `cache_store.py` | Entry quản lý cặp file và kiểm tra SHA-256. metadata và fresh tính tuổi, thời hạn. |
| `origin_demo.py` | matches ưu tiên ETag. do_GET trả 200 hoặc 304. POST /change tăng phiên bản. |
| `lab.py`, `demo.py` | Khởi động hai server trên loopback, chạy curl, đối chiếu log gốc và tùy chọn tcpdump. |
| `benchmark.py`, `chart.py` | Lấy mẫu, tính thống kê, xuất bảng và biểu đồ SVG. |
| `test_proxy.py`, `verify.py` | Kiểm thử chức năng và kiểm chứng riêng bộ minh chứng đã đóng gói. |

Mặc định proxy nhận GET với URL HTTP đầy đủ, lắng nghe trên 127.0.0.1, chỉ cho phép 127.0.0.1 hoặc localhost tại cổng origin. Có thể thêm đích HTTP do nhóm quản lý bằng `--allow ten-may:cong`. Proxy không xử lý HTTPS/CONNECT, không giải mã TLS. POST /change chỉ đi thẳng đến máy chủ thử nghiệm.

## Tài liệu sử dụng

- J. F. Kurose và K. W. Ross, *Computer Networking: A Top-Down Approach*, ấn bản 8, mục 2.2.5 và [Web Proxy Server Lab](https://gaia.cs.umass.edu/kurose_ross/programming.php).
- [RFC 9111, HTTP Caching, mục 4.2, 4.3 và 5.2](https://www.rfc-editor.org/rfc/rfc9111.html#section-4.2).
- [RFC 9110, thứ tự đánh giá điều kiện](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.2.2) và [304 Not Modified](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.4.5).
- [Tùy chọn proxy của curl](https://curl.se/docs/manpage.html#-x) và [bộ lọc HTTP của Wireshark](https://www.wireshark.org/docs/dfref/h/http.html).
