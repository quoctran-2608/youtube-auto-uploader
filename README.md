# YouTube Auto Uploader — v0.11.2

Ứng dụng Windows để quét video, đọc metadata CSV và upload nhiều video tuần tự lên kênh YouTube của bạn. Mặc định: **Unlisted**, **Not made for kids**, playlist đã cấu hình. Không tự đặt lịch Public.

## Bắt đầu nhanh — không cần cài Python

### Tải MP4 từ kênh hoặc playlist công khai

1. Giải nén toàn bộ gói Windows x64, giữ thư mục `tools` cạnh EXE, rồi mở **Tải MP4…**. Gói này đi kèm yt-dlp, FFmpeg, FFprobe và Deno. Nếu chạy từ mã nguồn, đặt các công cụ vào `tools` cạnh `app.py` hoặc cài vào PATH. Xem [nguồn và giấy phép](DOWNLOAD_TOOLS.md).
2. Dán **link kênh** (ví dụ `https://www.youtube.com/@tenkenh`) hoặc **link playlist**, rồi bấm **Quét danh sách**. Link kênh gốc quét video thường, Shorts, bản phát lại livestream và các playlist công khai tìm được từ tab Playlist của kênh. Link playlist riêng giữ thứ tự gốc. App báo playlist không đọc được và mục không khả dụng. Dùng tab `/videos`, `/shorts` hoặc `/streams` nếu chỉ cần một loại.
3. Chọn thư mục đích, chất lượng tối đa rồi bấm **Tải tất cả…** hoặc chọn một số dòng và bấm **Tải mục chọn…**. Hộp xác nhận cho biết dung lượng ước tính theo thời lượng và chất lượng, số mục chưa có thời lượng và dung lượng ổ còn trống. Ước tính chưa tính phần ghép/chuyển đổi hoặc các bản sao nếu ổ không hỗ trợ hard link. App tạm dừng khi chỗ trống dưới khoảng 256 MB trong quá trình tải. Hãy chỉ tải nội dung mà bạn được phép tải.
4. **Tạm dừng** giữ phần tải dở. Sau khi mở lại ứng dụng, mở **Tải MP4… → Tiếp tục** để chạy phần còn lại với thư mục và chất lượng đã lưu. Mục tải lỗi được ghi riêng và bạn có thể bấm **Tải lại mục lỗi**. Tiếp tục từ byte cũ tùy khả năng nối tiếp của nguồn.
5. MP4 được xác minh có hình, tiếng và thời lượng bằng FFprobe. Thư mục đích có các thư mục **Tên kênh → Tên playlist** với tên video đánh số theo thứ tự. Video không nằm trong playlist đã quét đặt ở **Ngoài playlist**. App giữ một bản MP4 theo Video ID trong `.youtube-library`, dùng hard link ở ổ hỗ trợ và bản sao ở ổ không hỗ trợ. Cùng Video ID đã lưu sẽ được dùng lại, kể cả khi bạn chọn chất lượng khác cho đợt sau.
6. **Kiểm tra kho** đối chiếu checksum để tìm tệp bị đổi, thiếu hoặc hỏng. Muốn đồng bộ bổ sung, quét lại và bấm **Tải tất cả…** với cùng thư mục đích. App dùng lại bản đã lưu, tạo đường dẫn theo tên và thứ tự mới, rồi bổ sung video còn thiếu. Các đường dẫn cũ vẫn được giữ. Tệp trùng tên có nội dung khác được đổi đuôi `.backup` khi cần tạo lại đường dẫn. Nếu ổ hỗ trợ hard link, bản v0.10.0 có thể được nhập lại từ MP4 khớp ID đã ghi trong archive sau khi qua FFprobe.
7. **Lưu / đặt lịch…** lưu link và tùy chọn kiểm tra video mới theo số giờ. Lịch kiểm tra khi ứng dụng đang mở và máy đang hoạt động. Nó ghi số video mới tìm thấy trong danh sách nguồn đã lưu. Việc tải bắt đầu khi bạn bấm tải hoặc tiếp tục.

Khung **Hàng đợi MP4** hiện tên video đang chạy, số mục đã xử lý và tiến độ của luồng đang tải, kèm tốc độ và thời gian còn lại khi yt-dlp có số liệu. Một video có thể tải hình và tiếng riêng trước khi ghép. Dòng chỉ hiện **Đã tải MP4** sau khi app kiểm tra và lưu tệp. Bấm **Đến video đang tải** để tìm dòng tương ứng, hoặc lọc **Cần kiểm tra** và nhấp đúp vào video để đọc lý do lỗi. **Nhật ký kỹ thuật** mở khi cần xem đầu ra của công cụ.

**Lịch sử tải** lưu từng lượt tải cùng thư mục, chất lượng và kết quả theo Video ID trên máy. Bạn có thể xem lại khi đổi thư mục hoặc mở lại ứng dụng. Khi nâng cấp, app giữ lượt đang lưu của bản cũ. Những lượt đã bị thay thế ở các bản trước không có dữ liệu để khôi phục.

Tính năng tải MP4 dùng [yt-dlp](https://github.com/yt-dlp/yt-dlp) và không cần OAuth hay quota YouTube Data API của tính năng upload. Mục riêng tư, bị xóa, cần đăng nhập hoặc livestream đang phát có thể bị bỏ qua. Nếu YouTube chặn hoặc giới hạn truy cập từ máy, xem lý do trong nhật ký. Bấm **Cập nhật yt-dlp…** để app lấy bản mới bằng trình cập nhật của yt-dlp và lưu trong AppData. Thao tác này giữ nguyên bản đi kèm.

### Upload

1. Mở [Releases](https://github.com/quoctran-2608/youtube-auto-uploader/releases/latest).
2. Tải **youtube-auto-uploader-v0.11.2-windows-x64.zip** trong phần Assets. Đây là gói Windows có `.exe`; nút **Code → Download ZIP** chỉ tải mã nguồn.
3. Giải nén toàn bộ vào thư mục local, ví dụ `D:\YouTubeAutoUploader`. Không chạy ngay trong ZIP, không tách `.exe` khỏi thư mục `_internal`.
4. Mở **YouTubeAutoUploader.exe**. Nếu cần upload, chủ kênh thiết lập OAuth trên máy này theo [SHARING.md](SHARING.md).
5. Lần đầu mở **Cài đặt**: nhập email/tên playlist, nhập OAuth JSON rồi kết nối YouTube và xác nhận đúng kênh một lần.
6. Từ lần sau: app tự kết nối bằng token lưu sẵn, làm mới token nếu còn dùng được, kiểm tra đúng kênh/playlist và tự quét thư mục lần trước. Không cần bấm Connect, xác nhận lại kênh hay chọn lại playlist. Nếu phải chọn giữa playlist trùng tên, app ghi nhớ ID đã chọn.
7. Chọn thư mục video đã tải offline. App quét cả các thư mục con ở mọi cấp, hiển thị đường dẫn tương đối. Giữ **Ctrl** hoặc **Shift** để chọn nhiều video, hoặc bấm **Chọn tất cả**.
8. Kiểm tra Audience và Visibility áp dụng cho các video được chọn → **Thêm video vào hàng đợi…** → xác nhận một lần.
9. App tải tuần tự. Mở **Hàng đợi** để xem từng mục, tạm dừng sau video hiện tại, tiếp tục hoặc xóa mục. Để app mở và máy không ngủ trong khi tải; nếu đóng app, mở lại để tự tiếp tục. Đợi video hiện tại kết thúc trước khi đóng.

Danh sách video và hàng đợi có cột **STT** và **Trạng thái**: dấu ✓ xanh là hoàn tất và đã xác minh; dấu ✕ đỏ là cần kiểm tra, có thể đã tải nhưng chưa xác minh xong; chấm vàng là đang tải hoặc đang chờ. Trạng thái theo lịch sử chỉ đối chiếu đường dẫn tại máy này, không chứng minh tệp chưa bị thay thế; app kiểm tra nội dung bằng SHA-256 trước khi tải để chặn trùng. Trạng thái không đồng bộ giữa các máy.

Dòng **Dự kiến hoàn thành** ước tính từ dữ liệu tiến độ/tốc độ trong lần mở app hiện tại và tổng dung lượng còn lại. Sau khi có tiến độ tải, con số cập nhật theo tốc độ thực tế, bao gồm thời gian đã dùng để kiểm tra tệp hiện tại; tốc độ mạng, thời gian xử lý từng video và giới hạn YouTube có thể làm kết quả thay đổi đáng kể. Khi đang chờ hạn mức hoặc thiếu dữ liệu tốc độ, app không đưa ra giờ hoàn thành. Đây là thời gian tải và xác minh hàng đợi, không phải thời gian YouTube xử lý xong video.

Hàng đợi lưu trên máy, gắn với đúng kênh, playlist, quyền riêng tư và đối tượng lúc xác nhận. Tệp phải vẫn ở nguyên đường dẫn và sẵn sàng offline. Khi gặp quota API, app chờ đến sau nửa đêm giờ Thái Bình Dương; giới hạn riêng của kênh không công bố giờ reset nên app chờ 24 giờ rồi thử lại, có thể phải chờ lâu hơn. Hàng đợi chỉ chạy khi app mở, có mạng, token còn hiệu lực và máy không ngủ; không tự chạy nền khi app đã đóng. Mục gián đoạn hoặc có kết quả không chắc chắn cần kiểm tra trong **Lịch sử** và YouTube Studio; app không tự tải lại mục đó. Mục khác vẫn tiếp tục.

Theo [Google](https://developers.google.com/youtube/v3/determine_quota_cost), quota mặc định hiện là 100 lệnh `videos.insert` mỗi ngày cho dự án, dùng chung với ứng dụng khác cùng dự án; giới hạn thực tế có thể khác. YouTube cũng áp dụng [giới hạn upload riêng cho từng kênh](https://developers.google.com/youtube/data/reference/rest/v3/errors), không có một con số chung được đảm bảo. App dựa vào lỗi thực tế thay vì dự đoán số còn lại.

**Muốn gửi cho bạn bè?** Gửi link Release hoặc gói Windows ZIP sạch. Đọc [hướng dẫn chia sẻ cùng kênh](SHARING.md): lời mời Editor/Manager trong Studio chưa dùng được với YouTube API. Không gửi mật khẩu, OTP, token hoặc thư mục AppData.

## Dùng bản source

Cần Windows 64-bit, Python 3.11+ có Tkinter, và Internet.

```powershell
git clone https://github.com/quoctran-2608/youtube-auto-uploader.git
cd youtube-auto-uploader
.\START.bat
```

Hoặc **Code → Download ZIP**, giải nén, nhấp đúp `START.bat`. Lần đầu script tạo `.venv` và cài phiên bản thư viện đã kiểm tra trong `requirements-lock.txt`; lần sau dùng lại. Gói `.exe` đã kèm Python và thư viện nên không cần bước này.

## Kết nối OAuth lần đầu

Chủ kênh thực hiện trên từng máy được tin cậy:

1. Trong [Google Cloud Console](https://console.cloud.google.com/), chọn project đã dành cho app; không cần billing.
2. Bật **YouTube Data API v3** nếu chưa bật.
3. **Google Auth Platform → Audience**: giữ **External / Testing**, thêm tài khoản chủ kênh vào Test users. Không cần thêm Gmail của người bạn nếu OAuth vẫn dùng tài khoản chủ kênh.
4. **Data Access**: cấu hình `youtube.force-ssl`, `openid`, `userinfo.email`.
5. **Clients → Create client → Desktop app**: tạo client cho máy nhận, tải JSON vào thư mục local bảo mật trên máy đó.
6. Trong app: **Cài đặt → Nhập OAuth JSON → Kết nối YouTube**. Chủ kênh tự đăng nhập và cấp quyền Google; không gửi thông tin đăng nhập qua chat.
7. Xác nhận tên kênh/Channel ID một lần. App lưu xác nhận theo email và Channel ID, chỉ hỏi lại khi chúng thay đổi. Playlist và thư mục được nhớ cho các lần sau.

Bấm **Cài đặt → Tài khoản & tên playlist** để nhập email Google và tên playlist chính xác. Các giá trị này chỉ lưu local trong settings.json, không nằm trong repo. `owner@example.com` là ví dụ, không phải tài khoản mặc định. Khi đổi kênh, app xác nhận lại playlist bằng API.

`youtube.force-ssl` cho phép upload, đọc kênh và quản lý playlist sau khi bạn xác nhận. Google cấp scope này cả khả năng sửa/xóa video, đánh giá, bình luận và phụ đề. App dùng quyền đó để tải và kiểm tra video, tạo playlist, thêm và gỡ mục khỏi playlist. `openid` và `userinfo.email` dùng để kiểm tra đúng email đã xác minh.

## Playlist theo thư mục

Nếu cạn hạn mức khi kết nối, YouTube có thể từ chối cả thao tác đọc kênh và playlist. App hiện thời điểm thử lại, lưu qua lần đóng/mở và tự kết nối bằng quyền đã lưu khi đến giờ.

**Khi đợt chuyển tạm dừng:** xem dòng **Sắp playlist** ở cửa sổ chính hoặc mở lại **Sắp playlist video cũ…**. App lưu từng mục đã xử lý và giữ các mục còn chờ cả khi đóng app. Nếu hết hạn mức API, app báo giờ thử lại (sau nửa đêm giờ Thái Bình Dương) và tiếp tục khi đang mở, đã kết nối đúng kênh. Nếu mất kết nối, kết nối lại rồi bấm **Chạy tiếp đợt này**. Với đợt dừng từ v0.9, lập lại danh sách bằng cùng nguồn MP3 hoặc lịch sử. App kiểm tra playlist đích theo Video ID để tránh thêm trùng.

- **Video mới:** bật **Playlist theo thư mục** rồi thêm video vào hàng đợi như thường. App lấy tên thư mục trực tiếp chứa mỗi MP4. Nếu MP4 được xuất chung một chỗ, bấm **Nguồn MP3…** và chọn thư mục gốc MP3. App sẽ đối chiếu tên MP4 với MP3, dùng tên thư mục chứa MP3 và báo riêng các clip chưa có tên khớp duy nhất. Chọn **Không** trong **Nguồn MP3…** để quay về dùng thư mục MP4. Cài đặt nguồn MP3 chỉ lưu trên máy.
- **Video cũ:** bấm **Sắp playlist video cũ…** rồi chọn **Dùng thư mục từng lưu trong lịch sử** hoặc **Chọn thư mục MP3 để đối chiếu tên**. Đường dẫn cũ vẫn dùng được khi tệp MP4 đã được chuyển hoặc dọn khỏi máy. Kiểm tra playlist đích trong bản xem trước. Chọn các dòng cần dùng rồi bấm **Áp dụng**. App chỉ xử lý bản ghi có Video ID trên kênh đang kết nối.
- **Quy tắc ghép:** khi đối chiếu MP3, app bỏ phần mở rộng, chuẩn hóa chữ hoa/thường và dấu phân cách, giữ dấu tiếng Việt. Tên khớp duy nhất được chọn sẵn trong bản xem trước video cũ. Tên tương tự từ 98% cần chọn thủ công. Tên trùng hoặc nhiều ứng viên gần giống được để lại để bạn kiểm tra. Với đường dẫn cũ, dùng nút **Chọn tất cả đề xuất rõ ràng** sau khi kiểm tra thư mục lưu trong lịch sử có đúng chủ đề.
- **Chuyển hay giữ playlist cũ:** mặc định gỡ khỏi playlist cũ ghi trong lịch sử sau khi app xác minh video đã nằm trong playlist đích. Bỏ tích ô này để video nằm trong cả hai playlist. App xử lý từng video bằng ID hiện có, nên bạn có thể lập lại danh sách nếu kết nối gián đoạn hoặc hết hạn mức. Playlist mới ở chế độ **Riêng tư**. Nếu có nhiều playlist cùng tên, app báo để bạn kiểm tra. Các tệp MP3 chỉ dùng để đối chiếu. Tệp tải lên vẫn là video.

**Testing có giới hạn 7 ngày:** Google có thể yêu cầu chủ kênh cấp quyền lại sau bảy ngày. Dùng **Cài đặt → Cấp quyền lại / đổi kênh** khi cần. Khi mở app, token không còn dùng được sẽ hiện nút kết nối lại; không tự mở trình duyệt hoặc hỏi lặp lại. Repo này không tự chuyển Production hoặc gửi xác minh.

## Mặc định và metadata

| Thiết lập | Mặc định |
| --- | --- |
| Playlist | playlist đã cấu hình; ID được tìm bằng `playlists.list(mine=true)` và gắn với Channel ID |
| Audience | Not made for kids (`selfDeclaredMadeForKids=false`) |
| Visibility | Unlisted (`privacyStatus="unlisted"`) |
| Lịch công khai | Không gửi `publishAt` |

Có thể đổi Audience/Visibility cho video đang chọn. Chỉ **Lưu làm mặc định** mới thay đổi mặc định cho các lần sau. Khi chọn video khác, app nạp lại mặc định đã lưu.

`metadata.csv` tùy chọn:

```csv
filename,title,description,tags,publish_at
clip-01.mp4,Tiêu đề tùy chỉnh,Mô tả video,tag1;tag2,2026-11-15 08:00
folder/clip-02.mp4,Tiêu đề khác,Mô tả khác,,
```

Không có dòng CSV thì dùng tên tệp làm tiêu đề; mô tả mặc định trống. App không tạo metadata bằng AI. Dùng đường dẫn tương đối để phân biệt tệp trùng basename. Tiêu đề tối đa 100 ký tự.

`config.json` giữ cấu hình xem trước: `start_date`, `daily_times`, `timezone`, `metadata_csv`, `default_description`, `default_tags`. App upload luôn quét thư mục con ngay cả khi `scan_subfolders` trong cấu hình cũ là false. **Lịch trong CSV chỉ để tham khảo và không được gửi lên YouTube.**

## Lỗi và chống upload trùng

**Lỗi upload (N)** gom các clip đỏ trong thư mục đang xem và hiện cách xử lý. **Thử lại nhóm này…** đưa các mục lỗi mạng hoặc lỗi tạm thời đủ điều kiện về hàng đợi với cài đặt cũ. Hạn mức ngày dùng giờ chờ hiện trong hàng đợi. Lỗi giới hạn tạm thời nhận được trước khi gửi tệp sẽ thử lại sau 15 phút. Nếu chưa rõ YouTube đã nhận video chưa, mở **YouTube Studio** để đối chiếu trước. Mục đã có Video ID có thể dùng **Hoàn tất theo Video ID** để kiểm tra và hoàn tất playlist.

Nhóm **Video trùng** hiện link YouTube bấm được nếu lịch sử có Video ID. Với lỗi cũ chỉ ghi playlist khác, bấm **Tìm link trùng bằng SHA-256** để đọc tệp và dò lịch sử nội dung đã upload trên máy này. Kết quả chỉ xác định được tệp có nội dung giống hệt. Khi thiếu bản ghi khớp, tùy chọn tra cứu tiêu đề trên kênh vẫn có thể đưa ra ứng viên để đối chiếu thủ công.

**Tự tìm và xóa hàng loạt:** chọn thư mục cần dọn → bấm **Tự tìm & xóa clip đã tải…**. Không cần chọn dòng nào. App quét lại video trong thư mục đó và mọi thư mục con, đối chiếu SHA-256 với lịch sử tải thành công của kênh trên máy này, rồi báo số clip và dung lượng có thể giải phóng. Bạn xác nhận một lần để xóa cả nhóm hoặc hủy để giữ nguyên tất cả. Các clip chưa tải, chưa xác minh, có lỗi hoặc không đọc được sẽ được giữ lại. App nhận ra bản sao và tệp đổi tên nếu nội dung giống hệt; không tự dọn ngoài thư mục bạn chọn và không có lịch xóa tự động.

**Xóa clip đang chọn:** chọn một hoặc nhiều clip tích xanh → bấm **Xóa clip đã chọn…** (hoặc chuột phải chọn lệnh xóa). Cả hai cách đều có cảnh báo xóa vĩnh viễn, không vào Thùng rác. Ngay trước khi xóa từng tệp, app kiểm tra lại SHA-256 và bản ghi `Uploaded`, Video ID, xác minh đầy đủ trên kênh này; clip không còn đủ điều kiện sẽ được giữ lại và báo lỗi.

Sau khi xóa thành công, dòng vẫn nằm trong danh sách chính với trạng thái màu xám **Đã xoá trong máy**; app không cho thêm dòng này vào hàng đợi. Bấm **Làm mới**, chọn lại thư mục hoặc mở lại app để quét thư mục thì tệp đã xóa không còn trong danh sách. Lịch sử và video YouTube không bị xóa. Xóa tệp trong thư mục Drive/OneDrive đồng bộ có thể đồng bộ thao tác xóa lên dịch vụ đó. Nếu có tệp bị khóa hoặc không đủ quyền, app báo tệp chưa được xóa.

**Chuột phải vào clip** trong danh sách chính:

- **Xem lỗi / hướng xử lý** (hoặc nhấp đúp): mở chi tiết lỗi đã lưu, Video ID nếu có và hướng xử lý. Chọn một clip cũng hiển thị tóm tắt lỗi dưới bảng. Ảnh chụp chỉ có chữ “Cần kiểm tra” không đủ xác định nguyên nhân; cần đọc chi tiết trên máy đã tải.
- **Thử lại / hoàn tất**: thêm lại mục để kiểm tra SHA-256. Nếu đã có Video ID, app chỉ hoàn tất playlist và xác minh theo cấu hình của lần tải gốc. Nếu kết quả tải trước chưa rõ và chưa có ID, app vẫn chặn tải mới; mở Lịch sử, kiểm tra Studio rồi đối chiếu ID. Lỗi tệp/metadata trước khi bắt đầu upload có thể thử lại sau khi sửa và quét lại.
- **Sao chép clip đã chọn** hoặc **Gom tất cả clip đỏ**: chọn thư mục đích. App giữ nguyên tệp gốc, tự thêm số khi trùng tên, báo tệp không sao chép được. “Tất cả” áp dụng cho danh sách thư mục đang quét. Bản sao vẫn có cùng SHA-256 nên không dùng để ép tải lại.
- **Kiểm tra lịch sử bằng nội dung SHA-256**: đọc nội dung tệp rồi tìm trong toàn bộ lịch sử của kênh trên máy này, kể cả khi đã đổi thư mục hoặc tên tệp.
- **Tìm video cùng tiêu đề trên kênh**: tra cứu clip đầu tiên đang chọn trong danh sách upload của kênh, hiển thị link các kết quả để tự đối chiếu. Tiêu đề khác vẫn có thể là cùng video; tiêu đề giống cũng có thể khác nội dung. App không tự gắn ID hay tự xác nhận trùng từ tên. Cách đọc danh sách upload dùng [channels.list](https://developers.google.com/youtube/v3/docs/channels/list) và [playlistItems.list](https://developers.google.com/youtube/v3/docs/playlistItems/list), phân trang đến hết và có thể cần thời gian/quota khi kênh nhiều video.

**Lịch sử không bị xóa khi đổi thư mục.** Database nằm ở `%LOCALAPPDATA%\YouTubeAutoUploader\history.sqlite3`, độc lập với thư mục video và thư mục giải nén app. Nội dung giống hệt được nhận ra qua SHA-256, kể cả đổi tên hoặc chép sang chỗ khác. Tệp đã biên tập hoặc mã hóa lại sẽ có SHA-256 khác. Hai máy có lịch sử độc lập; app không có đối chiếu tự động toàn bộ nội dung video trên YouTube.

| Trạng thái | Cách xử lý |
| --- | --- |
| `Uploaded` | API đã xác nhận video trong playlist; xem cột Audience/Visibility để biết xác minh riêng |
| `Playlist Pending` | Đã có Video ID. Mở **Lịch sử / Retry playlist**, chọn bản ghi và bấm **Retry playlist / kiểm tra**; không upload lại |
| `Upload Unknown` hoặc `Uploading` sau khi bị tắt đột ngột | Kiểm tra Studio. Nếu video đã có, dùng **Đối chiếu Video ID từ Studio** và nhập ID đúng 11 ký tự; không upload lại |
| Token hết hạn / bị thu hồi | **Cài đặt → Cấp quyền lại / đổi kênh**, để chủ kênh tự cấp quyền lại |
| Không thấy playlist cố định | Kiểm tra đúng kênh và tên trong Cài đặt. Chế độ theo thư mục sẽ tạo playlist đích khi cần |
| HTTP 403 | Kiểm tra API đã bật, scope, test user và quota; xem mã lỗi trong lịch sử |

Upload theo chunk 8 MiB bằng resumable upload, xử lý `308 Resume Incomplete` qua transport chuẩn của Google. SHA-256 chống trùng theo từng Channel ID kể cả khi đổi tên/đường dẫn. Video ID được lưu trước bước playlist. Trước khi thêm playlist, kiểm tra membership; sau khi thêm, chờ đọc xác minh nếu YouTube cập nhật chậm. Nếu app khởi động lại giữa upload, không tự mở phiên upload mới cho cùng nội dung.

**Chống trùng chỉ dựa vào lịch sử local trên máy đó.** Hai máy không chia sẻ database nên có thể upload cùng tệp. Khi nhiều người cùng làm, phân công người/tệp rõ ràng và kiểm tra Studio trước; app chưa có hàng đợi dùng chung.

## Nâng cấp từ bản trước

Tải bản Windows v0.11.2 và giải nén toàn bộ vào thư mục mới, mở `.exe` mới. Không cần chép token hoặc nhập lại credentials: app tiếp tục dùng dữ liệu ở `%LOCALAPPDATA%\YouTubeAutoUploader`. Lần đầu chuyển từ v0.2 có thể cần xác nhận kênh một lần để lưu chế độ ghi nhớ mới; các lần sau hoàn toàn tự khôi phục. Dữ liệu cá nhân chỉ nằm local, không nhúng vào gói phát hành.

Hộp xác nhận áp dụng cho toàn bộ nhóm video đã chọn. Cài đặt kết nối không lặp lại khi token/kênh/playlist vẫn hợp lệ.

## Dữ liệu riêng nằm ở đâu?

`%LOCALAPPDATA%\YouTubeAutoUploader`:

- `settings.json`: mặc định, thư mục đã chọn và Channel ID/Playlist ID.
- `credentials.bin`, `token.bin`: mã hóa Windows DPAPI cho tài khoản Windows hiện tại.
- `history.sqlite3`: SHA-256, Video ID, trạng thái và lỗi.
- `app.lock`: ngăn hai tiến trình app cùng dùng dữ liệu local.

Không gửi thư mục này cho người khác; token DPAPI không dùng được dưới tài khoản Windows khác. Credentials JSON gốc phải nằm ở thư mục local được bảo vệ, ngoài Drive/GitHub và ngoài các gói phân phối. Không xóa lịch sử nếu muốn giữ khả năng chống trùng. Không đưa database/token lên repo để đồng bộ nhiều máy.

## Kiểm thử và đóng gói

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build_windows.py
.\.venv\Scripts\python.exe package_app.py
```

- `build_windows.py`: gói Windows tại `dist/youtube-auto-uploader-v0.11.2-windows-x64.zip`, không kèm credentials/token/lịch sử/video.
- `package_app.py`: ZIP mã nguồn theo danh sách cho phép; báo cáo thiết lập cá nhân `SETUP_STATUS.md` không được publish.
- `YouTubeAutoUploader.exe --self-check output.json`: kiểm tra offline runtime, Tkinter, SDK, DPAPI, SQLite và transport 308; không đăng nhập hoặc upload video.

Kiểm thử tự động/máy chủ HTTP loopback không thay thế upload thật. OAuth, kênh, playlist, Audience/Visibility của lần dùng trước đã được kiểm tra bằng API thật; không upload lại video chỉ để thử bản đóng gói.

## Tài liệu chính thức

- [Quyền kênh và giới hạn YouTube API](https://support.google.com/youtube/answer/9481328?hl=vi)
- [OAuth Testing và giới hạn bảy ngày](https://support.google.com/cloud/answer/15549945?hl=en)
- [OAuth Desktop](https://developers.google.com/identity/protocols/oauth2/native-app)
- [Upload video](https://developers.google.com/youtube/v3/docs/videos/insert)
- [Thêm video vào playlist](https://developers.google.com/youtube/v3/docs/playlistItems/insert)
