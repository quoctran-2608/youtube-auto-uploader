YOUTUBE AUTO UPLOADER v0.12.1 — WINDOWS

TẢI TỪ YOUTUBE: Giữ thư mục tools cạnh EXE. Mở Tải từ YouTube… > dán link
video, playlist hoặc kênh > Quét danh sách > chọn thư mục và tích MP4, MP3, SRT.
Bấm Tải tất cả…, Tải mục chọn… hoặc Bổ sung tệp thiếu… nếu đã có kho.
Xem trạng thái từng định dạng trên bảng. Nhấp đúp để xem lỗi hoặc track phụ đề.
Dùng Thử lại lỗi để chọn một định dạng. Hàng đợi lưu qua lần đóng app, mở lại
rồi bấm Tiếp tục. Mở Lịch sử tải để xem lại kết quả từng lượt.
Kiểm tra kho để tìm MP4 bị thiếu/hỏng. Lưu / đặt lịch… để kiểm tra video mới khi app mở.
Dùng với video bạn được phép tải.

1. Giải nén TOÀN BỘ ZIP, mở YouTubeAutoUploader.exe, giữ nguyên _internal.
2. Để upload lần đầu, bấm Cài đặt: nhập email Google và tên playlist, nhập OAuth JSON,
   kết nối YouTube, tự cấp quyền Google và xác nhận đúng kênh một lần.
3. Chọn thư mục video. App quét luôn các thư mục con và nhớ thư mục, kênh, playlist và mặc định.
4. Những lần sau chỉ MỞ APP: tự kết nối, kiểm tra kênh/playlist và quét lại thư mục.
   Giữ Ctrl/Shift chọn nhiều video hoặc Chọn tất cả > Thêm video vào hàng đợi.
   Xác nhận một lần. App tải lần lượt; mở Hàng đợi để xem, tạm dừng hoặc xóa.
   Cột trạng thái: ✓ xanh hoàn tất, ✕ đỏ cần kiểm tra, ● vàng đang tải/chờ.
   Thời gian dự kiến tính từ tốc độ tải thực tế và có thể thay đổi.
5. Mặc định: Unlisted, Not made for kids, playlist bạn đã cấu hình.
   Bật Playlist theo thư mục để chọn playlist theo thư mục chứa MP4.
   Nguồn MP3… dùng thư mục chứa MP3 cùng tên khi video được xuất sang chỗ khác.
   Sắp playlist video cũ… cho xem trước và chuyển các video đã có ID.
   Nếu hết hạn mức, đợt sắp playlist được lưu và tự chạy tiếp sau giờ báo trên app.
   Khi mất kết nối, kết nối lại rồi chọn Chạy tiếp đợt này.
   Không đặt lịch công khai. Muốn đổi mặc định: sửa tùy chọn rồi Lưu mặc định.

Nâng cấp từ v0.2/v0.3: dùng lại dữ liệu local, không cần nhập lại JSON.
Có thể cần xác nhận kênh một lần để lưu chế độ ghi nhớ mới.
OAuth Testing có thể cần chủ kênh cấp lại sau 7 ngày. Khi cần, vào Cài đặt >
Cấp quyền lại / đổi kênh. App không tự mở trình duyệt khi khởi động.

Playlist Pending: Lịch sử > Retry playlist; không upload lại.
Chuột phải vào clip > Xem lỗi để đọc lý do và hướng xử lý.
Thử lại / hoàn tất: nếu đã có Video ID, chỉ hoàn tất playlist và xác minh.
Chuột phải > Sao chép hoặc Gom tất cả clip đỏ để kiểm tra trong thư mục riêng.
Không cần chọn clip: Tự tìm & xóa clip đã tải… > xem số clip/dung lượng > xác nhận.
App tìm trong thư mục đang chọn và các thư mục con, chỉ nhận nội dung có lịch sử thành công.
Hoặc chọn clip tích xanh > Xóa clip đã chọn… > đọc cảnh báo và xác nhận.
Xóa vĩnh viễn, không vào Thùng rác. Dòng giữ trạng thái Đã xoá trong máy
cho đến khi quét lại thư mục. Lịch sử và video trên YouTube được giữ nguyên.
Lịch sử giữ nguyên khi đổi folder; kiểm tra SHA-256 nhận ra cả tệp đổi tên.
Tìm cùng tiêu đề trên kênh chỉ đưa ra gợi ý để tự đối chiếu.
Upload Unknown: đối chiếu YouTube Studio và Video ID; không upload lại.
Hàng đợi lưu trên máy và tiếp tục khi mở app; không chạy khi app đóng hoặc máy ngủ.
Giữ nguyên đường dẫn tệp. Nếu YouTube báo hết quota, app chờ rồi thử lại.
Lịch sử chống trùng chỉ nằm trên từng máy. Không gửi token, credentials hay
thư mục AppData cho người khác. Người được mời Editor trong Studio chưa dùng
được YouTube API; xem SHARING.md để chọn cách cấp quyền phù hợp.

Đọc README.md và SHARING.md. Gói chưa ký số; giữ nguyên bảo vệ hệ thống nếu
bị chặn, dùng bản source hoặc nhờ quản trị viên kiểm tra.
Repo: https://github.com/quoctran-2608/youtube-auto-uploader
