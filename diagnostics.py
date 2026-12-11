"""Local diagnostics and non-destructive copies for inspection."""
import shutil
import re
from pathlib import Path
from storage import fingerprint
from core import scan_files


NETWORK_ERRORS = ('connectionreseterror', 'connectionabortederror', 'brokenpipeerror',
                  'timeouterror', 'socket.timeout', 'servernotfounderror', 'remotedisconnected',
                  'kết nối bị ngắt', 'kết nối quá thời gian')


def duplicate_video_id(error):
    match = re.search(r'Video đã có trong lịch sử:\s*([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])', error)
    return match[1] if match else ''


def video_url(video_id):
    return f'https://www.youtube.com/watch?v={video_id}' if re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id) else ''


def upload_issue(error, video_id='', history_state='', queue_state=''):
    """Return a short status and an actionable group, including for legacy errors."""
    detail = error.casefold()
    if 'video đã có trong lịch sử:' in detail or 'đã có video id nhưng dùng playlist khác' in detail:
        return 'Video trùng', 'Mở link YouTube đã ghi trong lịch sử. Nếu chưa có link, bấm “Tìm link trùng bằng SHA-256” để đối chiếu nội dung tệp.'
    if ('chưa rõ' in detail or 'chưa chắc chắn' in detail or history_state in ('Uploading', 'Upload Unknown')
            or queue_state == 'interrupted') and not video_id:
        cause = (' · YouTube giới hạn' if 'ratelimitexceeded' in detail or 'http 429' in detail
                 else ' · gián đoạn mạng' if any(code in detail for code in NETWORK_ERRORS) else '')
        return 'Chưa rõ kết quả' + cause, 'Kiểm tra YouTube Studio. Nếu tìm thấy video, dùng Lịch sử → Đối chiếu Video ID để tránh upload trùng.'
    if any(code in detail for code in ('token hết hạn', 'invalid_grant', 'autherror', 'http 401', 'cấp quyền lại')):
        return 'Cần kết nối lại', 'Mở Cài đặt → Cấp quyền lại / đổi kênh nếu app báo token hết hạn hoặc bị thu hồi.'
    if any(code in detail for code in ('quotaexceeded', 'uploadlimitexceeded', 'dailylimitexceeded')):
        return 'Hết hạn mức YouTube', 'Xem giờ thử lại trong Hàng đợi. Với mục đỏ đã có link, bấm “Hoàn tất theo Video ID” sau khi hạn mức khôi phục.'
    if video_id:
        return 'Đã có video · cần kiểm tra', 'Video đã có ID. Dùng Lịch sử → Retry playlist / kiểm tra để hoàn tất playlist hoặc xác minh.'
    if any(code in detail for code in NETWORK_ERRORS):
        return 'Kết nối bị ngắt', 'Kiểm tra kết nối Internet. Khi mạng ổn định và app đã kết nối YouTube, có thể thử lại nhóm này. App kiểm tra nội dung theo lịch sử trước khi gửi.'
    if 'ratelimitexceeded' in detail or 'http 429' in detail:
        return 'YouTube giới hạn tạm thời', 'Đợi một lúc rồi thử lại các mục chưa bắt đầu upload.'
    if 'http 503' in detail or 'backenderror' in detail:
        return 'YouTube tạm thời lỗi', 'Đợi một lúc rồi thử lại.'
    if any(code in detail for code in ('invalidtitle', 'invaliddescription', 'invalidtags', 'tiêu đề phải', 'mô tả tối đa')):
        return 'Thông tin video không hợp lệ', 'Kiểm tra tiêu đề, mô tả và tags trong metadata.csv rồi quét lại thư mục.'
    if any(code in detail for code in ('playlist', 'kênh oauth')):
        return 'Cần kiểm tra kênh / playlist', 'Kiểm tra kênh và playlist đích trong Cài đặt hoặc Hàng đợi.'
    if any(code in detail for code in ('tệp không', 'video không tồn tại', 'file not found', 'filenotfounderror', 'tệp đã thay đổi')):
        return 'Không đọc được tệp', 'Kiểm tra đường dẫn và tải tệp về máy đầy đủ, sau đó quét lại thư mục.'
    return 'Cần kiểm tra', 'Đọc chi tiết đã lưu. Nếu thiếu thông tin, kiểm tra Lịch sử và YouTube Studio trước khi thử lại.'


def copy_for_inspection(rows, destination):
    """Exclusive creation avoids overwriting originals or same-name copies."""
    destination = Path(destination)
    copied, failures = [], []
    for row in rows:
        source = Path(row['path'])
        target = None
        try:
            with source.open('rb') as incoming:
                for index in range(10000):
                    candidate = destination / (source.name if index == 0 else f'{source.stem} ({index}){source.suffix}')
                    try:
                        outgoing = candidate.open('xb')
                        target = candidate
                        break
                    except FileExistsError:
                        continue
                else:
                    raise ValueError('Quá nhiều tệp trùng tên tại thư mục đích.')
                with outgoing:
                    shutil.copyfileobj(incoming, outgoing, 8 * 1024 * 1024)
            copied.append(str(target))
        except Exception as error:
            if target is not None:
                target.unlink(missing_ok=True)
            failures.append(f'{source}: {type(error).__name__}')
    return copied, failures


def delete_uploaded_files(rows, history, channel):
    """Delete only exact file contents with a verified successful local record."""
    deleted, failures = [], []
    for row in rows:
        path = Path(row['path'])
        try:
            if not channel or path.is_symlink() or not path.is_file():
                raise ValueError('Tệp không tồn tại, là liên kết hoặc chưa xác định kênh.')
            before = path.stat()
            record = history.find(channel, fingerprint(path))
            if not record or record['state'] != 'Uploaded' or not record['video_id'] or not record['verified'] or record['error']:
                raise ValueError('Nội dung tệp chưa có bản ghi tải thành công và xác minh đầy đủ trên kênh này.')
            after = path.stat()
            if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                raise ValueError('Tệp đã thay đổi trong lúc kiểm tra; chưa xóa.')
            path.unlink()
            deleted.append(str(path))
        except Exception as error:
            failures.append(f'{path}: {error if isinstance(error, ValueError) else type(error).__name__}')
    return deleted, failures


def find_uploaded_files(folder, history, channel, progress=lambda value, text: None):
    """Find exact verified content within the chosen folder, without deleting."""
    if not channel:
        raise ValueError('Chưa xác định kênh. Hãy kết nối YouTube trước.')
    folder = Path(folder).absolute()
    resolved_folder = folder.resolve(strict=True)
    files = scan_files(folder, recursive=True)
    matches, failures = [], []
    for index, path in enumerate(files, 1):
        progress(0, f'Đang tìm clip đã tải: {index}/{len(files)} · {path.name}')
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(resolved_folder):
                continue
            record = history.find(channel, fingerprint(path))
            if record and record['state'] == 'Uploaded' and record['video_id'] and record['verified'] and not record['error']:
                matches.append({'path': str(path), 'filename': path.relative_to(folder).as_posix(),
                    'title': record['title'], 'size_mb': path.stat().st_size / (1024 * 1024),
                    'description': '', 'tags': '', 'publish_at': ''})
        except Exception as error:
            failures.append(f'{path}: {type(error).__name__}')
    return matches, len(files), failures
