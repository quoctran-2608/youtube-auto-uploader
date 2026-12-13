"""The public YouTube downloader window, independent of the upload queue."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import queue
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from media_download import APP_ROOT, MediaProcess, download_tool_paths, source_url, update_bundled_ytdlp
from media_library import DownloadJob, DownloadLibrary, QUALITIES, MIB, RESERVE, estimate_bytes
from storage import atomic_write, fingerprint


STATES = {
    '': 'Chưa xếp hàng', 'pending': 'Chờ tải', 'preparing': 'Đang chuẩn bị',
    'downloading': 'Đang tải', 'processing': 'Đang ghép MP4', 'verifying': 'Đang kiểm tra MP4',
    'saving': 'Đang lưu', 'done': 'Đã tải MP4', 'existing': 'Có trong kho',
    'failed': 'Lỗi tải', 'unavailable': 'Không khả dụng', 'cancelled': 'Đã hủy',
    'paused': 'Đã tạm dừng', 'space': 'Chờ dọn ổ đĩa', 'interrupted': 'Chờ tiếp tục',
    'missing': 'Thiếu tệp', 'damaged': 'Tệp đã thay đổi',
}
ACTIVE_STATES = ('preparing', 'downloading', 'processing', 'verifying', 'saving')
SAVED_STATES = ('done', 'existing')
ERROR_STATES = ('failed', 'unavailable', 'missing', 'damaged')
FILTERS = {
    'Tất cả': None, 'Đang xử lý': ACTIVE_STATES, 'Chờ / tạm dừng': ('pending', 'paused', 'space', 'interrupted'),
    'Đã lưu': SAVED_STATES, 'Cần kiểm tra': ERROR_STATES, 'Đã hủy': ('cancelled',), 'Chưa xếp hàng': ('',),
}


def job_state(job, key):
    state = job['queue'][key]
    if state == 'pending':
        return 'cancelled' if job['cancelled'] else job.get('pause_reason') or state
    return state


def job_summary(job, active=False):
    counts = Counter(job['queue'].values())
    finished = sum(counts[state] for state in (*SAVED_STATES, 'failed', 'unavailable'))
    pending = 'đã hủy' if job['cancelled'] else 'đang chờ'
    return (f"{finished}/{len(job['queue'])} đã xử lý · {counts['done']} tải mới · {counts['existing']} có trong kho"
            f" · {counts['pending'] - int(active)} {pending} · {counts['failed']} lỗi · {counts['unavailable']} không khả dụng")


def local_time(timestamp):
    return datetime.fromisoformat(timestamp).astimezone().strftime('%d/%m/%Y %H:%M:%S') if timestamp else '—'


class DownloadWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title('Tải MP4 từ YouTube')
        self.geometry('1000x750')
        self.minsize(760, 570)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.process = None
        self.downloading = False
        self.events = queue.Queue()
        self.catalog = None
        self.audit_states = {}
        self.job_store = DownloadJob(app.local / 'download-job.json')
        self.job = self.job_store.read()
        self.older_jobs = [job for job in self.job_store.saved_runs(self.job) if job is not self.job]
        self.active = None
        self.progress = {}
        self.row_jobs = {}
        self.history_window = None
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
        self.folder_box = ttk.Entry(folder_bar, textvariable=self.folder)
        self.folder_box.pack(side='left', fill='x', expand=True)
        self.folder_button = ttk.Button(folder_bar, text='Chọn thư mục…', command=self.choose_folder)
        self.folder_button.pack(side='left', padx=(8, 0))
        actions = ttk.Frame(panel)
        actions.pack(fill='x')
        self.scan_button = ttk.Button(actions, text='Quét danh sách', command=self.scan)
        self.download_button = ttk.Button(actions, text='Tải tất cả…', command=self.download)
        self.selected_button = ttk.Button(actions, text='Tải mục chọn…', command=lambda: self.download(True))
        self.quality = tk.StringVar(value=app.settings.data.get('download_quality', 'Tối đa 1080p'))
        self.quality_box = ttk.Combobox(actions, textvariable=self.quality, values=list(QUALITIES), state='readonly', width=17)
        self.stop_button = ttk.Button(actions, text='Tạm dừng', command=self.stop)
        for button in (self.scan_button, self.quality_box, self.download_button, self.selected_button, self.stop_button):
            button.pack(side='left', padx=(0, 7))
        queue_actions = ttk.Frame(panel)
        queue_actions.pack(fill='x', pady=(6, 0))
        self.resume_button = ttk.Button(queue_actions, text='Tiếp tục', command=self.resume)
        self.retry_button = ttk.Button(queue_actions, text='Tải lại mục lỗi', command=self.retry)
        self.cancel_button = ttk.Button(queue_actions, text='Hủy phần còn lại…', command=self.cancel_job)
        self.audit_button = ttk.Button(queue_actions, text='Kiểm tra kho', command=self.audit)
        self.update_button = ttk.Button(queue_actions, text='Cập nhật yt-dlp…', command=self.update_engine)
        for button in (self.resume_button, self.retry_button, self.cancel_button, self.audit_button, self.update_button):
            button.pack(side='left', padx=(0, 7))
        ttk.Button(queue_actions, text='Lịch sử tải', command=self.show_history).pack(side='right')

        activity = ttk.LabelFrame(panel, text='Hàng đợi MP4', padding=(8, 5))
        activity.pack(fill='x', pady=(9, 0))
        self.totals = tk.StringVar(value='Chưa có lượt tải.')
        self.current = tk.StringVar()
        self.metrics = tk.StringVar()
        ttk.Label(activity, textvariable=self.totals, wraplength=620).pack(anchor='w')
        self.current_frame = ttk.Frame(activity)
        self.current_frame.pack(fill='x', pady=(3, 0))
        self.follow_button = ttk.Button(self.current_frame, text='Đến video đang tải', command=self.follow_active)
        self.follow_button.pack(side='right', padx=(6, 0))
        ttk.Label(self.current_frame, textvariable=self.current, wraplength=460).pack(side='left', fill='x', expand=True)
        self.transfer = ttk.Frame(activity)
        self.progress_bar = ttk.Progressbar(self.transfer, length=145, mode='determinate', maximum=100)
        ttk.Label(self.transfer, textvariable=self.metrics, wraplength=620).pack(side='left', padx=(0, 8))
        self.progress_bar.pack(side='left', fill='x', expand=True)
        ttk.Label(panel, textvariable=self.summary, wraplength=780).pack(fill='x', pady=(10, 5))
        self.search = tk.StringVar()
        self.filter = tk.StringVar(value='Tất cả')
        self.sort = tk.StringVar(value='Thứ tự nguồn')
        filters = ttk.Frame(panel)
        filters.pack(fill='x', pady=(0, 5))
        ttk.Label(filters, text='Tìm theo tên hoặc ID').pack(side='left')
        ttk.Entry(filters, textvariable=self.search).pack(side='left', fill='x', expand=True, padx=6)
        ttk.Combobox(filters, textvariable=self.filter, values=list(FILTERS),
                     state='readonly', width=17).pack(side='left')
        ttk.Combobox(filters, textvariable=self.sort, values=('Thứ tự nguồn', 'Tên A–Z'),
                     state='readonly', width=16).pack(side='left', padx=(6, 0))
        list_frame = ttk.Frame(panel)
        list_frame.pack(fill='both', expand=True)
        self.table = ttk.Treeview(list_frame, columns=('order', 'title', 'id', 'state'), show='headings', height=8)
        self.table.heading('order', text='STT')
        self.table.heading('title', text='Video')
        self.table.heading('id', text='Video ID')
        self.table.heading('state', text='Trạng thái')
        self.table.column('order', width=50, stretch=False)
        self.table.column('id', width=120, stretch=False)
        self.table.column('state', width=160, stretch=False)
        self.table.tag_configure('active', foreground='#1855a0')
        self.table.tag_configure('saved', foreground='#187443')
        self.table.tag_configure('waiting', foreground='#8d5908')
        self.table.tag_configure('error', foreground='#a82324')
        table_scroll = ttk.Scrollbar(list_frame, orient='vertical', command=self.table.yview)
        self.table.configure(yscrollcommand=table_scroll.set)
        table_scroll.pack(side='right', fill='y')
        self.table.pack(side='left', fill='both', expand=True)
        footer = ttk.Frame(panel)
        footer.pack(fill='x', pady=(7, 0))
        ttk.Button(footer, text='Nhật ký kỹ thuật', command=self.toggle_log).pack(side='right', padx=(6, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=510).pack(side='left', fill='x', expand=True)
        self.log_frame = ttk.Frame(panel)
        self.log = tk.Text(self.log_frame, height=6, wrap='word', state='disabled')
        log_scroll = ttk.Scrollbar(self.log_frame, orient='vertical', command=self.log.yview)
        self.log.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side='right', fill='y')
        self.log.pack(side='left', fill='both', expand=True)
        self.url.trace_add('write', lambda *_: self.update_buttons())
        self.folder.trace_add('write', lambda *_: self.clear_audit())
        for variable in (self.search, self.filter, self.sort):
            variable.trace_add('write', lambda *_: self.render())
        self.table.bind('<<TreeviewSelect>>', lambda event: self.update_buttons())
        self.table.bind('<Double-1>', self.show_video_details)
        self.table.bind('<Return>', self.show_video_details)
        self.table.bind('<Button-3>', self.show_video_menu)
        self.video_menu = tk.Menu(self, tearoff=False)
        self.video_menu.add_command(label='Xem chi tiết', command=lambda: self.show_video(self.table.focus()))
        self.source_box.bind('<<ComboboxSelected>>', self.show_saved_source)
        if self.job:
            self.catalog = self.job['catalog']
            self.url.set(self.catalog['source'])
            self.folder.set(self.job['folder'])
            self.quality.set(self.job['quality'])
            self.render()
            self.show_job_status(self.job)
        self.update_activity()
        self.update_buttons()
        self.drain_timer = self.after(100, self.drain)
        self.schedule_timer = self.after(15000, self.check_schedule)

    def update_buttons(self):
        busy = self.process is not None
        for control in (self.folder_box, self.folder_button, self.source_box):
            control.configure(state='disabled' if busy else 'normal')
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

    def toggle_log(self):
        if self.log_frame.winfo_manager():
            self.log_frame.pack_forget()
        else:
            self.log_frame.pack(fill='x', pady=(4, 0))

    def choose_folder(self):
        folder = filedialog.askdirectory(title='Chọn thư mục đích cho MP4', initialdir=self.folder.get() or None, parent=self)
        if folder:
            self.folder.set(folder)

    def clear_audit(self):
        self.audit_states = {}
        self.render()

    def tools(self):
        tools = download_tool_paths(self.app.local)
        missing = [name for name, path in tools.items() if not path]
        if missing:
            self.status.set(f"Thiếu {', '.join(missing)}. Giải nén toàn bộ bản Windows và giữ thư mục tools cạnh file EXE.")
            return None
        return tools

    def run(self, status, work, done, download=False):
        if self.process:
            return
        process = self.process = MediaProcess()
        self.downloading = download
        if download:
            process.on_progress = lambda key, state, detail: self.events.put(('progress', key, state, detail))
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
            if event[0] == 'progress':
                self.on_progress(*event[1:])
                continue
            self.process = None
            self.downloading = False
            self.update_buttons()
            if event[0] == 'done':
                event[1](event[2], event[3])
            else:
                if self.job:
                    self.job = self.job_store.read()
                self.active = None
                self.progress = {}
                self.update_activity()
                self.render()
                self.update_buttons()
                self.status.set(f'Không hoàn tất. {event[1]}')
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

    def update_engine(self):
        if not (APP_ROOT / 'tools' / 'yt-dlp.exe').is_file():
            self.status.set('Cập nhật trong app cần gói Windows có sẵn yt-dlp. Với bản mã nguồn, cập nhật yt-dlp theo cách bạn đã cài.')
            return
        local = self.app.local
        engine = download_tool_paths(local)['yt-dlp']

        def done(success, cancelled):
            if success:
                self.status.set('yt-dlp đã sẵn sàng. Bấm Quét danh sách.')
            elif cancelled:
                self.status.set('Đã dừng cập nhật yt-dlp.')
            else:
                self.status.set('Cập nhật chưa hoàn tất. Mở Nhật ký kỹ thuật để xem chi tiết.')

        self.run('Đang kiểm tra cập nhật yt-dlp…',
                 lambda process, log: update_bundled_ytdlp(process, local, engine, log), done)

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
        position, _ = self.table.yview()
        self.table.delete(*self.table.get_children())
        if not self.catalog:
            return
        self.row_jobs = {}
        folder = os.path.normcase(os.path.abspath(self.folder.get().strip()))
        for job in ([self.job] if self.job else []) + self.older_jobs:
            if job['catalog']['source'] == self.catalog['source'] and os.path.normcase(os.path.abspath(job['folder'])) == folder:
                for key in job['queue']:
                    self.row_jobs.setdefault(key, job)
        allowed = FILTERS[self.filter.get()]
        needle = self.search.get().strip().casefold()
        items = list(enumerate(self.catalog['videos'].items(), 1))
        if self.sort.get() == 'Tên A–Z':
            items.sort(key=lambda item: item[1][1]['title'].casefold())
        for position, (key, video) in items:
            state = self.row_state(key)
            if needle and needle not in f"{video['title']} {key}".casefold():
                continue
            if allowed is not None and state not in allowed:
                continue
            self.table.insert('', 'end', iid=key, values=(position, video['title'], key, ''))
            self.paint_row(key, state)
        self.table.selection_set([key for key in selection if self.table.exists(key)])
        self.table.yview_moveto(position)
        self.summary.set(f"{self.catalog['channel']} · {len(items)} video · {len(self.catalog['playlists'])} playlist"
                         f" · {len(self.catalog['unavailable'])} mục không khả dụng khi quét")

    def row_state(self, key):
        job = self.row_jobs.get(key)
        if self.active and self.active[0] == key and job is self.job:
            return self.active[1]
        return self.audit_states.get(key, job_state(job, key) if job else '')

    def paint_row(self, key, state):
        label = STATES[state]
        if state == 'downloading' and (percent := self.transfer_percent()) is not None:
            label += f' · {percent:.0f}%'
        tag = ('active' if state in ACTIVE_STATES else 'saved' if state in SAVED_STATES else
               'error' if state in ERROR_STATES else 'waiting' if state in FILTERS['Chờ / tạm dừng'] else '')
        self.table.set(key, 'state', label)
        self.table.item(key, tags=(tag,) if tag else ())

    def transfer_percent(self):
        total = self.progress.get('total_bytes') or self.progress.get('total_bytes_estimate')
        downloaded = self.progress.get('downloaded_bytes')
        if isinstance(total, (int, float)) and total > 0 and isinstance(downloaded, (int, float)):
            return min(100, max(0, downloaded * 100 / total))
        return None

    def update_activity(self):
        if self.job:
            self.totals.set(job_summary(self.job, self.active is not None))
        if not self.active:
            self.current_frame.pack_forget()
            self.transfer.pack_forget()
            return
        key, state = self.active
        self.current.set(f"{STATES[state]} · {self.job['catalog']['videos'][key]['title']}")
        if not self.current_frame.winfo_manager():
            self.current_frame.pack(fill='x', pady=(3, 0))
        if state != 'downloading':
            self.transfer.pack_forget()
            return
        percent = self.transfer_percent()
        downloaded = self.progress.get('downloaded_bytes')
        total = self.progress.get('total_bytes') or self.progress.get('total_bytes_estimate')
        speed = self.progress.get('speed')
        eta = self.progress.get('eta')
        metrics = [f'Tiến độ luồng {percent:.0f}%' if percent is not None else 'Tiến độ luồng']
        if isinstance(downloaded, (int, float)):
            size = f'{downloaded / MIB:.1f}' if not isinstance(total, (int, float)) else f'{downloaded / MIB:.1f}/{total / MIB:.1f}'
            metrics.append(f'{size} MB')
        if isinstance(speed, (int, float)) and speed > 0:
            metrics.append(f'{speed / MIB:.2f} MB/s')
        if isinstance(eta, (int, float)) and eta >= 0:
            minutes, seconds = divmod(int(eta), 60)
            metrics.append(f'Còn khoảng {minutes:02d}:{seconds:02d}')
        self.metrics.set(' · '.join(metrics))
        self.progress_bar.configure(value=percent or 0)
        if not self.transfer.winfo_manager():
            self.transfer.pack(fill='x', pady=(3, 0))

    def on_progress(self, key, state, detail):
        former = self.active
        if state in ACTIVE_STATES:
            self.active = key, state
            self.progress = detail or {}
        else:
            self.active = None
            self.progress = {}
            self.job['queue'][key] = state
            error, timestamp = detail
            self.job.setdefault('finished', {})[key] = timestamp
            if error:
                self.job['errors'][key] = error
            else:
                self.job['errors'].pop(key, None)
        if former != self.active or not self.active:
            self.update_activity()
            if self.filter.get() != 'Tất cả':
                self.render()
        elif state == 'downloading':
            self.update_activity()
        if self.table.exists(key):
            self.paint_row(key, self.row_state(key))

    def follow_active(self):
        if not self.active:
            return
        key = self.active[0]
        if not self.table.exists(key):
            self.search.set('')
            self.filter.set('Tất cả')
        if self.table.exists(key):
            self.table.selection_set(key)
            self.table.focus(key)
            self.table.see(key)

    def video_detail(self, key, video, job, state):
        lines = [video['title'], f'Video ID: {key}', STATES[state]]
        if job:
            lines.append(f"Thư mục lưu: {job['folder']}")
            finished = job.get('finished', {}).get(key)
            if finished:
                lines.append(f'Kết quả lúc {local_time(finished)}')
            error = job['errors'].get(key)
            if error:
                reason = error.removeprefix('unavailable: ')
                if reason == 'unavailable':
                    reason = 'YouTube báo video không khả dụng hoặc video không còn công khai.'
                lines.extend(('', 'Lỗi gần nhất', reason))
        return '\n'.join(lines)

    def show_video_details(self, event):
        key = self.table.focus() if event.keysym == 'Return' else self.table.identify_row(event.y)
        if key:
            self.show_video(key)

    def show_video_menu(self, event):
        key = self.table.identify_row(event.y)
        if key:
            self.table.focus(key)
            try:
                self.video_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.video_menu.grab_release()

    def show_video(self, key):
        if self.table.exists(key):
            messagebox.showinfo('Chi tiết tải MP4', self.video_detail(key, self.catalog['videos'][key],
                                self.row_jobs.get(key), self.row_state(key)), parent=self)

    def show_history(self):
        if self.history_window and self.history_window.winfo_exists():
            self.history_window.lift()
            return
        window = self.history_window = tk.Toplevel(self)
        window.title('Lịch sử tải MP4')
        window.geometry('920x620')
        window.minsize(680, 460)
        panel = ttk.Frame(window, padding=12)
        panel.pack(fill='both', expand=True)
        header = ttk.Frame(panel)
        header.pack(fill='x', pady=(0, 5))
        ttk.Label(header, text='Chọn lượt tải để xem kết quả từng video.').pack(side='left')
        ttk.Button(header, text='Làm mới', command=lambda: refresh()).pack(side='right')
        run_frame = ttk.Frame(panel)
        run_frame.pack(fill='x')
        runs = ttk.Treeview(run_frame, columns=('time', 'source', 'quality'), show='headings', height=5, selectmode='browse')
        for column, label, width in (('time', 'Bắt đầu', 170), ('source', 'Kênh / playlist', 420),
                                     ('quality', 'Chất lượng', 130)):
            runs.heading(column, text=label)
            runs.column(column, width=width, stretch=column == 'source')
        run_scroll = ttk.Scrollbar(run_frame, orient='vertical', command=runs.yview)
        runs.configure(yscrollcommand=run_scroll.set)
        run_scroll.pack(side='right', fill='y')
        runs.pack(side='left', fill='x', expand=True)
        info = tk.StringVar(master=window)
        ttk.Label(panel, textvariable=info, wraplength=650).pack(fill='x', pady=(7, 5))
        frame = ttk.Frame(panel)
        frame.pack(fill='both', expand=True)
        videos = ttk.Treeview(frame, columns=('title', 'status', 'time'), show='headings', selectmode='browse')
        for column, label, width in (('title', 'Video', 410), ('status', 'Trạng thái', 160), ('time', 'Kết quả lúc', 170)):
            videos.heading(column, text=label)
            videos.column(column, width=width, stretch=column == 'title')
        scroll = ttk.Scrollbar(frame, orient='vertical', command=videos.yview)
        videos.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        videos.pack(side='left', fill='both', expand=True)
        detail_frame = ttk.Frame(panel)
        detail_frame.pack(fill='x', pady=(6, 0))
        detail = tk.Text(detail_frame, wrap='word', height=6, state='disabled')
        detail_scroll = ttk.Scrollbar(detail_frame, orient='vertical', command=detail.yview)
        detail.configure(yscrollcommand=detail_scroll.set)
        detail_scroll.pack(side='right', fill='y')
        detail.pack(side='left', fill='both', expand=True)
        snapshots = {}

        def show_text(value):
            detail.configure(state='normal')
            detail.delete('1.0', 'end')
            detail.insert('1.0', value)
            detail.configure(state='disabled')

        def selected_run():
            return snapshots.get(runs.selection()[0]) if runs.selection() else None

        def snapshot_state(job, key):
            if self.downloading and job['id'] == self.job['id'] and job['queue'][key] == 'pending':
                return self.active[1] if self.active and key == self.active[0] else 'pending'
            return job_state(job, key)

        def show_run(event=None):
            previous = videos.selection()
            videos.delete(*videos.get_children())
            job = selected_run()
            if not job:
                info.set('Chưa có lượt tải.')
                show_text('')
                return
            info.set(f"{job_summary(job)}\n{job['folder']}")
            show_text('Chọn video để xem Video ID và chi tiết kết quả.')
            for key in job['queue']:
                videos.insert('', 'end', iid=key, values=(job['catalog']['videos'][key]['title'],
                              STATES[snapshot_state(job, key)], local_time(job.get('finished', {}).get(key))))
            if previous and videos.exists(previous[0]):
                videos.selection_set(previous[0])
                show_result()

        def show_result(event=None):
            job = selected_run()
            if job and videos.selection():
                key = videos.selection()[0]
                show_text(self.video_detail(key, job['catalog']['videos'][key], job, snapshot_state(job, key)))

        def refresh():
            identifier = runs.selection()[0] if runs.selection() else ''
            selected_video = videos.selection()[0] if videos.selection() else ''
            jobs = ([self.job] if self.job else []) + self.older_jobs
            snapshots.clear()
            snapshots.update((job['id'], job) for job in jobs)
            runs.delete(*runs.get_children())
            for job in jobs:
                catalog = job['catalog']
                title = catalog['playlists'][0]['name'] if catalog['source'].split('?')[0].endswith('/playlist') and catalog['playlists'] else catalog['channel']
                runs.insert('', 'end', iid=job['id'], values=(local_time(job['created_at']), title, job['quality']))
            if jobs:
                runs.selection_set(identifier if identifier in snapshots else jobs[0]['id'])
            show_run()
            if selected_video and videos.exists(selected_video):
                videos.selection_set(selected_video)
                videos.see(selected_video)
                show_result()

        runs.bind('<<TreeviewSelect>>', show_run)
        videos.bind('<<TreeviewSelect>>', show_result)
        refresh()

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
        self.older_jobs = [job for job in self.job_store.saved_runs(self.job) if job is not self.job]
        self.resume()

    def show_job_status(self, job):
        states = job['queue'].values()
        if job['cancelled']:
            self.status.set('Đã hủy các mục còn chờ. Xem kết quả trong Lịch sử tải.')
        elif 'pending' in states:
            reason = job.get('pause_reason')
            self.status.set('Ổ đĩa sắp đầy. Dọn chỗ trống rồi bấm Tiếp tục.' if reason == 'space' else
                            'Còn video chờ tải. Bấm Tiếp tục để chạy phần còn lại.')
        elif any(state in ('failed', 'unavailable') for state in states):
            self.status.set('Đã chạy hết hàng đợi. Chọn Cần kiểm tra và nhấp đúp vào video để xem lý do.')
        else:
            self.status.set('Đã hoàn tất hàng đợi. Kết quả được lưu trong Lịch sử tải.')

    def resume(self):
        if self.process or not self.job or self.job['cancelled']:
            return
        tools = self.tools()
        if not tools:
            return
        job = self.job_store.read()
        self.job = job
        self.catalog = job['catalog']
        self.url.set(self.catalog['source'])
        self.quality.set(job['quality'])
        self.folder.set(job['folder'])
        job['pause_reason'] = ''
        self.audit_states = {}
        self.render()
        self.update_activity()

        def done(result, cancelled):
            self.job = result
            self.active = None
            self.progress = {}
            self.update_activity()
            self.show_job_status(result)
            self.render()
            self.update_buttons()

        def work(process, log):
            return self.job_store.run(self.job_store.read(), process, tools, log, process.on_progress)

        self.run('Đang xử lý hàng đợi MP4. Nhấp đúp video để xem chi tiết.', work, done, download=True)

    def retry(self):
        if self.process or not self.job or self.job['cancelled']:
            return
        for key, state in self.job['queue'].items():
            if state in ('failed', 'unavailable'):
                self.job['queue'][key] = 'pending'
                self.job.get('finished', {}).pop(key, None)
        self.job_store.save(self.job)
        self.resume()

    def cancel_job(self):
        if self.process or not self.job:
            return
        if messagebox.askyesno('Hủy phần còn lại', 'Bỏ phần còn chờ của hàng đợi này? Các tệp trên đĩa được giữ.', parent=self):
            self.job['cancelled'] = True
            self.job_store.save(self.job)
            self.update_activity()
            self.show_job_status(self.job)
            self.render()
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
                statuses[key] = 'existing' if state == 'ready' else 'damaged' if state == 'damaged' else 'missing'
                if state != 'ready':
                    log(f'{key}: ' + ('tệp thiếu hoặc đã di chuyển' if state == 'missing' else 'tệp đã thay đổi hoặc hư hỏng'))
                elif catalog and key in catalog['videos']:
                    for place in library.places(catalog, key):
                        if not place.is_file():
                            counts['missing_view'] += 1
                            statuses[key] = 'missing'
                            log(f'Thiếu: {place}')
                        elif not place.samefile(library.file(key)) and (place.stat().st_size != library.records[key]['size']
                                                                        or fingerprint(place) != library.records[key]['sha256']):
                            counts['damaged_view'] += 1
                            statuses[key] = 'damaged'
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
            self.status.set('Bấm Tạm dừng và đợi tác vụ dừng trước khi đóng cửa sổ.')
            return
        if any(source.get('hours') for source in self.sources.values()):
            self.withdraw()
        else:
            self.destroy()

    def destroy(self):
        self.after_cancel(self.drain_timer)
        self.after_cancel(self.schedule_timer)
        super().destroy()
