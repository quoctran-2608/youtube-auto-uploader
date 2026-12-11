"""The public YouTube downloader window, independent of the upload queue."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import queue
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from media_download import MediaProcess, PACKAGES, source_url, tool_path
from media_library import DownloadJob, DownloadLibrary, QUALITIES, MIB, RESERVE, estimate_bytes
from storage import atomic_write


class DownloadWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title('Tải MP4 từ YouTube')
        self.geometry('1000x750')
        self.minsize(680, 530)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.process = None
        self.events = queue.Queue()
        self.catalog = None
        self.audit_states = {}
        self.job_store = DownloadJob(app.local / 'download-job.json')
        self.job = self.job_store.read()
        self.sources_path = app.local / 'download-sources.json'
        self.sources = json.loads(self.sources_path.read_text(encoding='utf-8')) if self.sources_path.exists() else {}
        self.url = tk.StringVar(value=app.settings.data.get('download_source', ''))
        self.folder = tk.StringVar(value=app.settings.data.get('download_folder', ''))
        self.status = tk.StringVar()
        self.summary = tk.StringVar(value='Quét kênh hoặc playlist để xem trước danh sách video.')

        panel = ttk.Frame(self, padding=14)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='Link kênh hoặc playlist YouTube').pack(anchor='w')
        source_bar = ttk.Frame(panel)
        source_bar.pack(fill='x', pady=(4, 10))
        self.source_box = ttk.Combobox(source_bar, textvariable=self.url, values=list(self.sources))
        self.source_box.pack(side='left', fill='x', expand=True)
        ttk.Button(source_bar, text='Lưu / đặt lịch…', command=self.save_source).pack(side='left', padx=(7, 0))
        ttk.Label(panel, text='Thư mục lưu MP4').pack(anchor='w')
        folder_bar = ttk.Frame(panel)
        folder_bar.pack(fill='x', pady=(4, 9))
        ttk.Entry(folder_bar, textvariable=self.folder).pack(side='left', fill='x', expand=True)
        ttk.Button(folder_bar, text='Chọn thư mục…', command=self.choose_folder).pack(side='left', padx=(8, 0))
        actions = ttk.Frame(panel)
        actions.pack(fill='x')
        self.install_button = ttk.Button(actions, text='Cài công cụ tải…', command=self.install)
        self.scan_button = ttk.Button(actions, text='Quét danh sách', command=self.scan)
        self.download_button = ttk.Button(actions, text='Tải tất cả…', command=self.download)
        self.selected_button = ttk.Button(actions, text='Tải mục chọn…', command=lambda: self.download(True))
        self.quality = tk.StringVar(value=app.settings.data.get('download_quality', 'Tối đa 1080p'))
        self.quality_box = ttk.Combobox(actions, textvariable=self.quality, values=list(QUALITIES), state='readonly', width=17)
        self.stop_button = ttk.Button(actions, text='Tạm dừng', command=self.stop)
        for button in (self.install_button, self.scan_button, self.quality_box, self.download_button, self.selected_button, self.stop_button):
            button.pack(side='left', padx=(0, 7))
        queue_actions = ttk.Frame(panel)
        queue_actions.pack(fill='x', pady=(6, 0))
        self.resume_button = ttk.Button(queue_actions, text='Tiếp tục', command=self.resume)
        self.retry_button = ttk.Button(queue_actions, text='Tải lại mục lỗi', command=self.retry)
        self.cancel_button = ttk.Button(queue_actions, text='Hủy phần còn lại…', command=self.cancel_job)
        self.audit_button = ttk.Button(queue_actions, text='Kiểm tra kho', command=self.audit)
        self.update_button = ttk.Button(queue_actions, text='Cập nhật yt-dlp…', command=lambda: self.install(update=True))
        for button in (self.resume_button, self.retry_button, self.cancel_button, self.audit_button, self.update_button):
            button.pack(side='left', padx=(0, 7))
        ttk.Label(panel, textvariable=self.summary, wraplength=780).pack(fill='x', pady=(10, 5))
        self.search = tk.StringVar()
        self.filter = tk.StringVar(value='Tất cả')
        self.sort = tk.StringVar(value='Thứ tự nguồn')
        filters = ttk.Frame(panel)
        filters.pack(fill='x', pady=(0, 5))
        ttk.Label(filters, text='Tìm theo tên hoặc ID').pack(side='left')
        ttk.Entry(filters, textvariable=self.search).pack(side='left', fill='x', expand=True, padx=6)
        ttk.Combobox(filters, textvariable=self.filter, values=('Tất cả', 'Còn thiếu', 'Đã lưu', 'Lỗi'),
                     state='readonly', width=14).pack(side='left')
        ttk.Combobox(filters, textvariable=self.sort, values=('Thứ tự nguồn', 'Tên A–Z'),
                     state='readonly', width=16).pack(side='left', padx=(6, 0))
        list_frame = ttk.Frame(panel)
        list_frame.pack(fill='both', expand=True)
        self.table = ttk.Treeview(list_frame, columns=('order', 'title', 'id', 'state'), show='headings', height=8)
        self.table.heading('order', text='STT')
        self.table.heading('title', text='Video đã quét')
        self.table.heading('id', text='Video ID')
        self.table.heading('state', text='Trạng thái')
        self.table.column('order', width=50, stretch=False)
        self.table.column('id', width=120, stretch=False)
        self.table.column('state', width=130, stretch=False)
        table_scroll = ttk.Scrollbar(list_frame, orient='vertical', command=self.table.yview)
        self.table.configure(yscrollcommand=table_scroll.set)
        table_scroll.pack(side='right', fill='y')
        self.table.pack(side='left', fill='both', expand=True)
        ttk.Label(panel, textvariable=self.status, wraplength=780).pack(fill='x', pady=(9, 5))
        log_frame = ttk.Frame(panel)
        log_frame.pack(fill='x')
        self.log = tk.Text(log_frame, height=7, wrap='word', state='disabled')
        log_scroll = ttk.Scrollbar(log_frame, orient='vertical', command=self.log.yview)
        self.log.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side='right', fill='y')
        self.log.pack(side='left', fill='both', expand=True)
        self.url.trace_add('write', lambda *_: self.update_buttons())
        self.folder.trace_add('write', lambda *_: self.clear_audit())
        for variable in (self.search, self.filter, self.sort):
            variable.trace_add('write', lambda *_: self.render())
        self.table.bind('<<TreeviewSelect>>', lambda event: self.update_buttons())
        self.table.bind('<Double-1>', self.show_download_error)
        self.source_box.bind('<<ComboboxSelected>>', self.show_saved_source)
        if self.job:
            self.catalog = self.job['catalog']
            self.url.set(self.catalog['source'])
            self.folder.set(self.job['folder'])
            self.quality.set(self.job['quality'])
            self.render()
            self.show_job(self.job)
        self.update_buttons()
        self.drain_timer = self.after(100, self.drain)
        self.schedule_timer = self.after(15000, self.check_schedule)

    def update_buttons(self):
        busy = self.process is not None
        self.install_button.configure(state='disabled' if busy else 'normal')
        self.update_button.configure(state='disabled' if busy else 'normal')
        self.audit_button.configure(state='disabled' if busy else 'normal')
        self.scan_button.configure(state='disabled' if busy else 'normal')
        states = tuple(self.job['queue'].values()) if self.job else ()
        resumable = 'pending' in states and not self.job['cancelled']
        self.resume_button.configure(state='normal' if not busy and resumable else 'disabled')
        self.cancel_button.configure(state='normal' if not busy and resumable else 'disabled')
        self.retry_button.configure(state='normal' if not busy and any(s in ('failed', 'unavailable') for s in states)
                                    and not self.job['cancelled'] else 'disabled')
        try:
            matches = self.catalog and source_url(self.url.get()) == self.catalog['source']
        except ValueError:
            matches = False
        can_start = not busy and matches and self.catalog['videos'] and not resumable
        self.download_button.configure(state='normal' if can_start else 'disabled')
        self.selected_button.configure(state='normal' if can_start and self.table.selection() else 'disabled')
        self.stop_button.configure(state='normal' if busy and not self.process.cancelled.is_set() else 'disabled')

    def choose_folder(self):
        folder = filedialog.askdirectory(title='Chọn thư mục đích cho MP4', initialdir=self.folder.get() or None, parent=self)
        if folder:
            self.folder.set(folder)

    def clear_audit(self):
        if self.audit_states:
            self.audit_states = {}
            self.render()

    def tools(self):
        tools = {name: tool_path(name) for name in PACKAGES}
        if tools['ffmpeg']:
            sibling = Path(tools['ffmpeg']).with_name('ffprobe.exe' if Path(tools['ffmpeg']).suffix.lower() == '.exe' else 'ffprobe')
            tools['ffprobe'] = str(sibling) if sibling.is_file() else tool_path('ffprobe')
        missing = [name for name, path in tools.items() if not path]
        if missing:
            self.status.set(f"Thiếu {', '.join(missing)}. Chọn Cài công cụ tải… để thiết lập.")
            return None
        return tools

    def run(self, status, work, done):
        if self.process:
            return
        process = self.process = MediaProcess()
        self.status.set(status)
        self.update_buttons()

        def worker():
            def log(line):
                self.events.put(('line', line))

            try:
                self.events.put(('done', done, work(process, log), process.cancelled.is_set()))
            except Exception as error:
                self.events.put(('error', str(error)))

        threading.Thread(target=worker, daemon=True).start()

    def drain(self):
        lines = []
        for _ in range(250):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event[0] == 'line':
                lines.append(event[1])
                continue
            self.process = None
            self.update_buttons()
            if event[0] == 'done':
                event[1](event[2], event[3])
            else:
                self.status.set('Không hoàn tất. Xem chi tiết bên dưới.')
                lines.append(event[1])
        if lines:
            self.log.configure(state='normal')
            self.log.insert('end', '\n'.join(lines) + '\n')
            line_count = int(self.log.index('end-1c').split('.')[0])
            if line_count > 500:
                self.log.delete('1.0', f'{line_count - 499}.0')
            self.log.see('end')
            self.log.configure(state='disabled')
        self.drain_timer = self.after(100, self.drain)

    def install(self, update=False):
        winget = tool_path('winget')
        if not winget:
            self.status.set('Không thấy WinGet. Cài Trình cài đặt ứng dụng của Microsoft hoặc cài yt-dlp, FFmpeg và Deno rồi mở lại app.')
            return
        prompt = ('WinGet sẽ cập nhật yt-dlp từ kho winget.' if update else
                  'WinGet sẽ cài yt-dlp, FFmpeg và Deno còn thiếu từ kho winget.')
        if not messagebox.askokcancel('Công cụ tải MP4', prompt + ' Tiếp tục để chấp nhận điều khoản của các gói.', parent=self):
            return

        def work(process, log):
            for name, package in (('yt-dlp', PACKAGES['yt-dlp']),) if update else PACKAGES.items():
                installed = tool_path(name)
                if process.cancelled.is_set() or (installed and not update):
                    continue
                action = 'upgrade' if update and installed else 'install'
                log(f'WinGet: {action} {name}…')
                code = process.run([winget, action, '--id', package, '--exact', '--source', 'winget',
                                    '--accept-source-agreements', '--accept-package-agreements', '--disable-interactivity'], log)
                if code:
                    log(f'WinGet trả mã {code} cho {name}. Xem kết quả ở trên.')
                    if update:
                        return False
            return True

        def done(success, cancelled):
            if cancelled:
                self.status.set('Đã dừng thiết lập. Có thể bấm Cài công cụ tải… để tiếp tục phần còn thiếu.')
            elif success and self.tools():
                self.status.set('Công cụ đã sẵn sàng. Bấm Quét danh sách.')
            elif update:
                self.status.set('Xem kết quả cập nhật trong nhật ký.')

        self.run('Đang thiết lập công cụ tải…', work, done)

    def scan(self, scheduled_source=None):
        try:
            source = scheduled_source or source_url(self.url.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        tools = self.tools()
        if not tools:
            return
        if not scheduled_source:
            self.summary.set('Đang đọc danh sách video…')

        def done(result, cancelled):
            if cancelled:
                self.status.set('Đã dừng quét.')
                return
            if source in self.sources:
                saved = self.sources[source]
                known = set(saved.get('seen', ()))
                new = len(result['videos'].keys() - known) if 'seen' in saved else 0
                saved['seen'] = sorted(known | result['videos'].keys())
                saved['last_new'] = new
                self.write_sources()
            if not scheduled_source or self.url.get() == source:
                self.catalog = result
                self.audit_states = {}
                self.render()
            if scheduled_source:
                self.status.set(f"Kiểm tra định kỳ xong cho {result['channel']}. {self.sources[source]['last_new']} video mới.")
            else:
                self.status.set('Chọn thư mục và tải toàn bộ hoặc chọn clip trong bảng.')
            if result['incomplete']:
                self.status.set(self.status.get() + ' Quét chưa đủ playlist: ' + ', '.join(result['incomplete']))
            self.update_buttons()

        self.run('Đang quét YouTube…', lambda process, log: process.scan_catalog(tools, source, log), done)

    def render(self):
        selection = self.table.selection()
        self.table.delete(*self.table.get_children())
        if not self.catalog:
            return
        same_source = (self.job and self.job['catalog']['source'] == self.catalog['source'] and
                       self.job['folder'] == self.folder.get().strip())
        states = self.job['queue'] if same_source else {}
        names = {'pending': 'Chờ tải', 'done': 'Đã lưu', 'existing': 'Có trong kho', 'failed': 'Lỗi',
                 'unavailable': 'Không khả dụng'}
        selected_filter = self.filter.get()
        needle = self.search.get().strip().casefold()
        items = list(enumerate(self.catalog['videos'].items(), 1))
        if self.sort.get() == 'Tên A–Z':
            items.sort(key=lambda item: item[1][1]['title'].casefold())
        for position, (key, video) in items:
            state = self.audit_states.get(key, states.get(key, ''))
            if needle and needle not in f"{video['title']} {key}".casefold():
                continue
            if selected_filter == 'Còn thiếu' and state in ('done', 'existing'):
                continue
            if selected_filter == 'Đã lưu' and state not in ('done', 'existing'):
                continue
            if selected_filter == 'Lỗi' and state not in ('failed', 'unavailable'):
                continue
            self.table.insert('', 'end', iid=key, values=(position, video['title'], key, names.get(state, 'Chưa kiểm tra')))
        self.table.selection_set([key for key in selection if self.table.exists(key)])
        self.summary.set(f"{self.catalog['channel']} · {len(items)} video · {len(self.catalog['playlists'])} playlist"
                         f" · {len(self.catalog['unavailable'])} mục không khả dụng khi quét")

    def show_download_error(self, event):
        key = self.table.identify_row(event.y)
        if self.job and key and key in self.job['errors']:
            detail = self.job['errors'][key]
            if detail == 'unavailable':
                detail = 'YouTube báo video không khả dụng hoặc video không còn đáp ứng bộ lọc công khai.'
            messagebox.showinfo('Chi tiết tải MP4', detail, parent=self)

    def download(self, only_selected=False):
        if self.process or not self.catalog or self.job and not self.job['cancelled'] and 'pending' in self.job['queue'].values():
            return
        if source_url(self.url.get()) != self.catalog['source']:
            return
        selected = set(self.table.selection()) if only_selected else None
        ids = [key for key in self.catalog['videos'] if selected is None or key in selected]
        if not ids:
            return
        path = self.folder.get().strip()
        if not path or not Path(path).is_dir():
            self.status.set('Chọn thư mục lưu đang tồn tại.')
            return
        folder = Path(path).resolve()
        tools = self.tools()
        if not tools:
            return
        library = DownloadLibrary(folder)
        quality = self.quality.get()
        needed, unknown = estimate_bytes([self.catalog['videos'][key] for key in ids if library.status(key) != 'ready'], quality)
        free = shutil.disk_usage(folder).free
        estimate = f'{needed / MIB:,.0f} MB ước tính' + (f', còn {unknown} video chưa rõ dung lượng' if unknown else '')
        extra = '\nƯớc tính vượt chỗ trống hiện tại. App sẽ tạm dừng khi sắp đầy ổ.' if needed + RESERVE > free else ''
        if not messagebox.askyesno('Tải MP4', f'{len(ids)} video → {folder}\n'
                                   f'{estimate}. Ổ còn {free / MIB:,.0f} MB.{extra}\n\n'
                                   'Chỉ tải nội dung bạn được phép lưu.', parent=self):
            return
        self.app.settings.data.update(download_source=self.catalog['source'], download_folder=str(folder), download_quality=quality)
        self.app.settings.save()
        self.job = self.job_store.start(folder, self.catalog, ids, quality)
        self.resume()

    def show_job(self, job):
        counts = Counter(job['queue'].values())
        prefix = 'Đã hủy phần còn lại. ' if job['cancelled'] else ''
        self.status.set(prefix + f"{counts['done']} MP4 mới · {counts['existing']} có trong kho · {counts['pending']} còn chờ "
                        f"· {counts['failed']} lỗi · {counts['unavailable']} không khả dụng khi tải.")

    def resume(self):
        if self.process or not self.job or self.job['cancelled']:
            return
        tools = self.tools()
        if not tools:
            return
        job = self.job_store.read()

        def done(result, cancelled):
            self.job = result
            self.audit_states = {}
            self.show_job(result)
            self.render()
            self.update_buttons()

        self.run('Đang xử lý hàng đợi MP4…', lambda process, log: self.job_store.run(job, process, tools, log), done)

    def retry(self):
        if self.process or not self.job or self.job['cancelled']:
            return
        for key, state in self.job['queue'].items():
            if state in ('failed', 'unavailable'):
                self.job['queue'][key] = 'pending'
        self.job_store.save(self.job)
        self.resume()

    def cancel_job(self):
        if self.process or not self.job:
            return
        if messagebox.askyesno('Hủy phần còn lại', 'Bỏ phần còn chờ của hàng đợi này? Các tệp trên đĩa được giữ.', parent=self):
            self.job['cancelled'] = True
            self.job_store.save(self.job)
            self.show_job(self.job)
            self.update_buttons()

    def audit(self):
        path = self.folder.get().strip()
        if self.process or not path or not Path(path).is_dir():
            self.status.set('Chọn thư mục kho MP4 cần kiểm tra.')
            return
        catalog = self.catalog

        def work(process, log):
            library = DownloadLibrary(path)
            counts = Counter()
            statuses = {}
            for key in library.records:
                if process.cancelled.is_set():
                    break
                state = library.status(key, verify=True)
                counts[state] += 1
                statuses[key] = 'existing' if state == 'ready' else 'failed' if state == 'damaged' else ''
                if state != 'ready':
                    log(f'{key}: ' + ('tệp thiếu hoặc đã di chuyển' if state == 'missing' else 'tệp đã thay đổi hoặc hư hỏng'))
                elif catalog and key in catalog['videos']:
                    for place in library.places(catalog, key):
                        if not place.is_file():
                            counts['missing_view'] += 1
                            statuses[key] = ''
                            log(f'Thiếu: {place}')
                        elif not place.samefile(library.file(key)) and (place.stat().st_size != library.records[key]['size']
                                                                        or fingerprint(place) != library.records[key]['sha256']):
                            counts['damaged_view'] += 1
                            statuses[key] = 'failed'
                            log(f'Tệp đã thay đổi: {place}')
            return counts, statuses

        def done(result, cancelled):
            counts, statuses = result
            self.audit_states = statuses
            self.render()
            heading = 'Đã dừng kiểm tra' if cancelled else 'Kiểm tra kho xong'
            self.status.set(f"{heading}. {counts['ready']} nguyên vẹn · {counts['missing']} thiếu · {counts['damaged']} thay đổi"
                            f" · {counts['missing_view']} bản trong playlist thiếu · {counts['damaged_view']} đã thay đổi.")

        self.run('Đang đọc mã kiểm tra nội dung các tệp…', work, done)

    def write_sources(self):
        atomic_write(self.sources_path, json.dumps(self.sources, ensure_ascii=False).encode('utf-8'))
        self.source_box.configure(values=list(self.sources))

    def show_saved_source(self, event=None):
        source = self.sources.get(self.url.get(), {})
        if 'last_new' in source:
            self.status.set(f"Lần kiểm tra gần nhất phát hiện {source['last_new']} video mới.")

    def save_source(self):
        if self.process:
            return
        try:
            source = source_url(self.url.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        saved = self.sources.get(source, {})
        hours = simpledialog.askinteger('Lưu nguồn và đặt lịch',
            'Kiểm tra video mới mỗi bao nhiêu giờ? Nhập 0 để chỉ lưu nguồn. Lịch chạy trong lúc ứng dụng mở.',
            initialvalue=saved.get('hours', 0), minvalue=0, maxvalue=720, parent=self)
        if hours is None:
            return
        self.sources[source] = saved
        saved.update(hours=hours, next_at=(datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat())
        if self.catalog and self.catalog['source'] == source:
            saved['seen'] = sorted(set(saved.get('seen', ())) | self.catalog['videos'].keys())
        self.write_sources()
        self.status.set('Đã lưu nguồn.' + (f' Kiểm tra video mới mỗi {hours} giờ khi app mở.' if hours else ''))

    def check_schedule(self):
        try:
            if not self.process:
                now = datetime.now(timezone.utc)
                for source, saved in self.sources.items():
                    hours = saved.get('hours')
                    if hours and datetime.fromisoformat(saved['next_at']) <= now:
                        saved['next_at'] = (now + timedelta(hours=hours)).isoformat()
                        self.write_sources()
                        self.scan(scheduled_source=source)
                        break
        finally:
            self.schedule_timer = self.after(15000, self.check_schedule)

    def stop(self):
        if self.process:
            self.process.cancelled.set()
            self.status.set('Đang dừng…')
            self.update_buttons()

    def close(self):
        if self.process:
            self.status.set('Bấm Dừng và đợi tác vụ dừng trước khi đóng cửa sổ.')
            return
        if any(source.get('hours') for source in self.sources.values()):
            self.withdraw()
        else:
            self.destroy()

    def destroy(self):
        self.after_cancel(self.drain_timer)
        self.after_cancel(self.schedule_timer)
        super().destroy()
