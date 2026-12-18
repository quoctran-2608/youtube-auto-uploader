"""The public YouTube downloader window, independent of the upload queue."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from media_download import APP_ROOT, MediaProcess, download_tool_paths, source_url, update_bundled_ytdlp
from media_library import (BITRATES, FORMATS, MIB, QUALITIES, RESERVE, RETRYABLE, DownloadJob, DownloadLibrary,
                           caption_suffix, estimate_bytes, mp3_suffix, outputs_for, output_total)
from media_subtitles import language_code
from storage import atomic_write, fingerprint


STATES = {
    '': 'Chưa xếp hàng', 'pending': 'Chờ tải', 'preparing': 'Đang chuẩn bị',
    'downloading': 'Đang tải', 'processing': 'Đang chuyển đổi', 'verifying': 'Đang kiểm tra',
    'saving': 'Đang lưu', 'done': 'Đã tải', 'existing': 'Có trong kho',
    'failed': 'Lỗi tải', 'unavailable': 'Không khả dụng', 'cancelled': 'Đã hủy',
    'paused': 'Đã tạm dừng', 'space': 'Chờ dọn ổ đĩa', 'interrupted': 'Chờ tiếp tục',
    'missing': 'Thiếu tệp', 'damaged': 'Tệp đã thay đổi', 'no_subs': 'Không có phụ đề',
    'unknown_language': 'Chưa rõ ngôn ngữ', 'unverified': 'Chưa xác minh', 'caption_limit': 'Chờ YouTube',
}
SUBTITLES = {'Ngôn ngữ gốc': 'original', 'Tiếng Việt': 'vi', 'Tiếng Anh': 'en',
             'Ngôn ngữ khác': 'other', 'Tất cả phụ đề chính thức': 'official'}
ACTIVE_STATES = ('preparing', 'downloading', 'processing', 'verifying', 'saving')
SAVED_STATES = ('done', 'existing')
ERROR_STATES = (*RETRYABLE, 'missing', 'damaged')
FILTERS = {
    'Tất cả': None, 'Đang xử lý': ACTIVE_STATES, 'Chờ / tạm dừng': ('pending', 'paused', 'space', 'interrupted', 'caption_limit'),
    'Đã lưu': SAVED_STATES, 'Cần kiểm tra': ERROR_STATES, 'Đã hủy': ('cancelled',), 'Chưa xếp hàng': ('',),
}


def product_state(job, fmt, state):
    if state != 'pending':
        return state
    if job['cancelled']:
        return 'cancelled'
    if (fmt == 'srt' and job.get('caption_retry_at') and
            datetime.fromisoformat(job['caption_retry_at']) > datetime.now(timezone.utc)):
        return 'caption_limit'
    reason = job.get('pause_reason')
    return reason if reason and reason != 'caption_limit' else 'pending'


def format_totals(job):
    counts = {fmt: Counter() for fmt in job.get('formats', ['mp4'])}
    for key in job['queue']:
        for fmt, result in outputs_for(job, key).items():
            counts[fmt][result['state']] += 1
    summaries = []
    for fmt, states in counts.items():
        saved = states['done'] + states['existing']
        missing = states['no_subs'] + states['unavailable']
        errors = states['failed'] + states['unverified'] + states['unknown_language']
        parts = [f'{fmt.upper()} {saved}/{states.total()} đã lưu']
        if errors:
            parts.append(f'{errors} cần kiểm tra')
        if missing:
            parts.append(f'{missing} không có / không khả dụng')
        if states['pending']:
            parts.append(f"{states['pending']} {'đã hủy' if job['cancelled'] else 'chưa xong'}")
        summaries.append(' · '.join(parts))
    return '\n'.join(summaries)


def local_time(timestamp):
    return datetime.fromisoformat(timestamp).astimezone().strftime('%d/%m/%Y %H:%M:%S') if timestamp else '—'


class DownloadWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title('Tải từ YouTube · MP4, MP3 và SRT')
        self.geometry('1080x780')
        self.minsize(780, 610)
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
        self.active_format = 'mp4'
        self.shutdown_enabled = tk.BooleanVar(master=self, value=False)
        self.shutdown_timer = None
        self.progress = {}
        self.row_jobs = {}
        self.history_window = None
        self.sources_path = app.local / 'download-sources.json'
        self.sources = json.loads(self.sources_path.read_text(encoding='utf-8')) if self.sources_path.exists() else {}
        self.url = tk.StringVar(value=app.settings.data.get('download_source', ''))
        self.folder = tk.StringVar(value=app.settings.data.get('download_folder', ''))
        self.status = tk.StringVar()
        self.summary = tk.StringVar(value='Quét video, playlist hoặc kênh để xem danh sách.')

        panel = ttk.Frame(self, padding=14)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='Link video, playlist hoặc kênh YouTube').pack(anchor='w')
        source_bar = ttk.Frame(panel)
        source_bar.pack(fill='x', pady=(4, 10))
        self.source_box = ttk.Combobox(source_bar, textvariable=self.url, values=list(self.sources))
        self.source_box.pack(side='left', fill='x', expand=True)
        ttk.Button(source_bar, text='Lưu / đặt lịch…', command=self.save_source).pack(side='left', padx=(7, 0))
        ttk.Label(panel, text='Thư mục lưu').pack(anchor='w')
        folder_bar = ttk.Frame(panel)
        folder_bar.pack(fill='x', pady=(4, 9))
        self.folder_box = ttk.Entry(folder_bar, textvariable=self.folder)
        self.folder_box.pack(side='left', fill='x', expand=True)
        self.folder_button = ttk.Button(folder_bar, text='Chọn thư mục…', command=self.choose_folder)
        self.folder_button.pack(side='left', padx=(8, 0))
        self.format_options(panel)
        actions = ttk.Frame(panel)
        actions.pack(fill='x')
        self.scan_button = ttk.Button(actions, text='Quét danh sách', command=self.scan)
        self.download_button = ttk.Button(actions, text='Tải tất cả…', command=self.download)
        self.selected_button = ttk.Button(actions, text='Tải mục chọn…', command=lambda: self.download(True))
        self.supplement_button = ttk.Button(actions, text='Bổ sung tệp thiếu…', command=lambda: self.download(supplement=True))
        self.stop_button = ttk.Button(actions, text='Tạm dừng', command=self.stop)
        for button in (self.scan_button, self.download_button, self.selected_button, self.supplement_button, self.stop_button):
            button.pack(side='left', padx=(0, 7))
        queue_actions = ttk.Frame(panel)
        queue_actions.pack(fill='x', pady=(6, 0))
        self.resume_button = ttk.Button(queue_actions, text='Tiếp tục', command=self.resume)
        self.retry_button = ttk.Menubutton(queue_actions, text='Thử lại lỗi')
        self.retry_menu = tk.Menu(self.retry_button, tearoff=False)
        self.retry_button.configure(menu=self.retry_menu)
        self.retry_menu.add_command(label='Tất cả định dạng', command=self.retry)
        for fmt in FORMATS:
            self.retry_menu.add_command(label=fmt.upper(), command=lambda fmt=fmt: self.retry((fmt,)))
        self.cancel_button = ttk.Button(queue_actions, text='Hủy phần còn lại…', command=self.cancel_job)
        self.audit_button = ttk.Button(queue_actions, text='Kiểm tra kho', command=self.audit)
        self.update_button = ttk.Button(queue_actions, text='Cập nhật yt-dlp…', command=self.update_engine)
        for button in (self.resume_button, self.retry_button, self.cancel_button, self.audit_button, self.update_button):
            button.pack(side='left', padx=(0, 7))
        ttk.Button(queue_actions, text='Lịch sử tải', command=self.show_history).pack(side='right')

        activity = ttk.LabelFrame(panel, text='Hàng đợi tải', padding=(8, 5))
        activity.pack(fill='x', pady=(9, 0))
        self.totals = tk.StringVar(value='Chưa có lượt tải.')
        self.current = tk.StringVar()
        self.metrics = tk.StringVar()
        ttk.Label(activity, textvariable=self.totals, wraplength=620).pack(anchor='w')
        if os.name == 'nt':
            ttk.Checkbutton(activity, text='Tắt máy khi tải xong', variable=self.shutdown_enabled,
                            command=self.shutdown_option_changed).pack(anchor='w', pady=(4, 0))
        self.shutdown_notice = ttk.Frame(activity)
        self.shutdown_text = tk.StringVar(master=self)
        ttk.Label(self.shutdown_notice, textvariable=self.shutdown_text).pack(side='left', padx=(0, 8))
        ttk.Button(self.shutdown_notice, text='Hủy tắt máy', command=self.cancel_shutdown).pack(side='left')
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
        self.table = ttk.Treeview(list_frame, columns=('order', 'title', *FORMATS), show='headings', height=8)
        self.table.heading('order', text='STT')
        self.table.heading('title', text='Video')
        self.table.column('order', width=50, stretch=False)
        self.table.column('title', width=410, minwidth=150)
        for fmt in FORMATS:
            self.table.heading(fmt, text=fmt.upper())
            self.table.column(fmt, width=133, stretch=False)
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
        self.location_menu = tk.Menu(self.video_menu, tearoff=False)
        self.video_menu.add_cascade(label='Mở vị trí tệp', menu=self.location_menu)
        self.source_box.bind('<<ComboboxSelected>>', self.show_saved_source)
        if self.job:
            self.catalog = self.job['catalog']
            self.url.set(self.catalog['source'])
            self.folder.set(self.job['folder'])
            self.restore_options(self.job)
            self.render()
            self.show_job_status(self.job)
        self.update_activity()
        self.show_format_options()
        self.update_buttons()
        self.drain_timer = self.after(100, self.drain)
        self.schedule_timer = self.after(15000, self.check_schedule)

    def format_options(self, panel):
        data = self.app.settings.data
        group = ttk.LabelFrame(panel, text='Định dạng tải', padding=(7, 4))
        group.pack(fill='x', pady=(0, 8))
        row = ttk.Frame(group)
        row.pack(fill='x')
        self.format_vars, self.format_checks = {}, []
        for fmt, label in zip(FORMATS, ('MP4 · Video', 'MP3 · Âm thanh', 'SRT · Phụ đề')):
            var = self.format_vars[fmt] = tk.BooleanVar(value=fmt in data.get('download_formats', ('mp4',)))
            check = ttk.Checkbutton(row, text=label, variable=var, command=self.options_changed)
            check.pack(side='left', padx=(0, 12))
            self.format_checks.append(check)
        self.options_row = ttk.Frame(group)
        self.options_row.pack(fill='x')
        self.mp4_options = ttk.Frame(self.options_row)
        ttk.Label(self.mp4_options, text='MP4').pack(side='left', padx=(0, 4))
        self.quality = tk.StringVar(value=data.get('download_quality', 'Tối đa 1080p'))
        self.quality_box = ttk.Combobox(self.mp4_options, textvariable=self.quality, values=list(QUALITIES), state='readonly', width=16)
        self.quality_box.pack(side='left')
        self.mp3_options = ttk.Frame(self.options_row)
        self.bitrate = tk.StringVar(value=str(data.get('download_bitrate', 128)))
        ttk.Label(self.mp3_options, text='MP3').pack(side='left', padx=(0, 4))
        self.bitrate_box = ttk.Combobox(self.mp3_options, textvariable=self.bitrate, values=BITRATES, state='readonly', width=5)
        self.bitrate_box.pack(side='left')
        ttk.Label(self.mp3_options, text='kbps').pack(side='left', padx=(4, 0))
        self.bitrate_note = ttk.Label(group, text='Bitrate MP3 cao hơn làm tệp lớn hơn. Chất lượng nguồn giữ nguyên.')
        self.srt_options = ttk.Frame(group)
        self.caption_choice = tk.StringVar()
        self.caption_language = tk.StringVar()
        self.allow_auto = tk.BooleanVar(value=data.get('download_caption_auto', True))
        self.set_caption_choice(data.get('download_caption', 'original'))
        ttk.Label(self.srt_options, text='SRT').pack(side='left', padx=(0, 4))
        self.caption_box = ttk.Combobox(self.srt_options, textvariable=self.caption_choice,
                                        values=list(SUBTITLES), state='readonly', width=24)
        self.caption_box.pack(side='left')
        self.caption_entry = ttk.Entry(self.srt_options, textvariable=self.caption_language, width=9)
        self.auto_check = ttk.Checkbutton(self.srt_options, variable=self.allow_auto, text='Dùng phụ đề tự động khi thiếu bản chính thức')
        self.caption_box.bind('<<ComboboxSelected>>', lambda event: self.show_format_options())

    def set_caption_choice(self, value):
        self.caption_choice.set(next((label for label, code in SUBTITLES.items() if code == value), 'Ngôn ngữ khác'))
        self.caption_language.set(value if value not in SUBTITLES.values() else '')

    def options_changed(self):
        self.show_format_options()
        self.update_buttons()

    def show_format_options(self):
        for fmt, frame in (('mp4', self.mp4_options), ('mp3', self.mp3_options)):
            frame.pack_forget()
            if self.format_vars[fmt].get():
                frame.pack(side='left', padx=(0, 14), pady=3)
        self.bitrate_note.pack_forget()
        self.srt_options.pack_forget()
        if self.format_vars['mp3'].get():
            self.bitrate_note.pack(anchor='w')
        if self.format_vars['srt'].get():
            self.srt_options.pack(fill='x', pady=(4, 0))
        self.caption_entry.pack_forget()
        self.auto_check.pack_forget()
        option = SUBTITLES[self.caption_choice.get()]
        if option == 'other':
            self.caption_entry.pack(side='left', padx=(6, 0))
        if option != 'official':
            self.auto_check.pack(side='left', padx=(8, 0))

    def update_buttons(self):
        busy = self.process is not None
        for control in (self.folder_box, self.folder_button, self.source_box):
            control.configure(state='disabled' if busy else 'normal')
        for control in (*self.format_checks, self.caption_entry, self.auto_check):
            control.state(['disabled' if busy else '!disabled'])
        for control in (self.quality_box, self.bitrate_box, self.caption_box):
            control.configure(state='disabled' if busy else 'readonly')
        self.update_button.configure(state='disabled' if busy else 'normal')
        self.audit_button.configure(state='disabled' if busy else 'normal')
        self.scan_button.configure(state='disabled' if busy else 'normal')
        states = tuple(self.job['queue'].values()) if self.job else ()
        resumable = 'pending' in states and not self.job['cancelled']
        self.resume_button.configure(state='normal' if not busy and resumable and not self.caption_waiting() else 'disabled')
        self.cancel_button.configure(state='normal' if not busy and resumable else 'disabled')
        retry_formats = {fmt for key in self.job['queue'] for fmt, result in outputs_for(self.job, key).items()
                         if result['state'] in RETRYABLE} if self.job else set()
        self.retry_button.configure(state='normal' if not busy and retry_formats and not self.job['cancelled'] else 'disabled')
        for index, fmt in enumerate(FORMATS, 1):
            self.retry_menu.entryconfigure(index, state='normal' if fmt in retry_formats else 'disabled')
        try:
            matches = self.catalog and source_url(self.url.get()) == self.catalog['source']
        except ValueError:
            matches = False
        can_start = (not busy and matches and self.catalog['videos'] and not resumable and
                     any(var.get() for var in self.format_vars.values()))
        self.download_button.configure(state='normal' if can_start else 'disabled')
        self.selected_button.configure(state='normal' if can_start and self.table.selection() else 'disabled')
        self.supplement_button.configure(state='normal' if can_start else 'disabled')
        self.stop_button.configure(state='normal' if busy and not self.process.cancelled.is_set() else 'disabled')

    def toggle_log(self):
        if self.log_frame.winfo_manager():
            self.log_frame.pack_forget()
        else:
            self.log_frame.pack(fill='x', pady=(4, 0))

    def choose_folder(self):
        folder = filedialog.askdirectory(title='Chọn thư mục lưu', initialdir=self.folder.get() or None, parent=self)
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
        if self.shutdown_timer is not None:
            self.cancel_shutdown()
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
        scroll, _ = self.table.yview()
        self.table.delete(*self.table.get_children())
        if not self.catalog:
            return
        self.row_jobs = {}
        folder = os.path.normcase(os.path.abspath(self.folder.get().strip()))
        matching = [job for job in ([self.job] if self.job else []) + self.older_jobs
                    if os.path.normcase(os.path.abspath(job['folder'])) == folder]
        for job in matching:
            if job['catalog']['source'] == self.catalog['source']:
                for key in job['queue']:
                    for fmt in outputs_for(job, key):
                        self.row_jobs.setdefault(key, {}).setdefault(fmt, job)
        for job in matching:
            if job['catalog']['source'] != self.catalog['source']:
                for key in self.catalog['videos'].keys() & job['queue'].keys():
                    for fmt, result in outputs_for(job, key).items():
                        if result['state'] in SAVED_STATES:
                            self.row_jobs.setdefault(key, {}).setdefault(fmt, job)
        allowed = FILTERS[self.filter.get()]
        needle = self.search.get().strip().casefold()
        items = list(enumerate(self.catalog['videos'].items(), 1))
        if self.sort.get() == 'Tên A–Z':
            items.sort(key=lambda item: item[1][1]['title'].casefold())
        for position, (key, video) in items:
            states = {self.row_state(key, fmt) for fmt in FORMATS}
            if needle and needle not in f"{video['title']} {key}".casefold():
                continue
            if allowed is not None and not states.intersection(allowed):
                continue
            self.table.insert('', 'end', iid=key, values=(position, video['title']))
            self.paint_row(key)
        self.table.selection_set([key for key in selection if self.table.exists(key)])
        self.table.yview_moveto(scroll)
        self.summary.set(f"{self.catalog['channel']} · {len(items)} video · {len(self.catalog['playlists'])} playlist"
                         f" · {len(self.catalog['unavailable'])} mục không khả dụng khi quét")

    def row_state(self, key, fmt):
        job = self.row_jobs.get(key, {}).get(fmt)
        if self.active and self.active[0] == key and job is self.job and self.active_format == fmt:
            return self.active[1]
        state = outputs_for(job, key)[fmt]['state'] if job else ''
        if job:
            state = product_state(job, fmt, state)
        audited = self.audit_states.get((key, fmt))
        return audited if audited and state not in FILTERS['Chờ / tạm dừng'] else state

    def paint_row(self, key):
        states = []
        for fmt in FORMATS:
            state = self.row_state(key, fmt)
            states.append(state)
            label = STATES[state] if state else '—'
            if state == 'downloading' and (percent := self.transfer_percent()) is not None:
                label += f' · {percent:.0f}%'
            self.table.set(key, fmt, label)
        present = set(states)
        tag = ('active' if present.intersection(ACTIVE_STATES) else 'error' if present.intersection(ERROR_STATES) else
               'waiting' if present.intersection(FILTERS['Chờ / tạm dừng']) else 'saved' if present.intersection(SAVED_STATES) else '')
        self.table.item(key, tags=(tag,) if tag else ())

    def transfer_percent(self):
        total = self.progress.get('total_bytes') or self.progress.get('total_bytes_estimate')
        downloaded = self.progress.get('downloaded_bytes')
        if isinstance(total, (int, float)) and total > 0 and isinstance(downloaded, (int, float)):
            return min(100, max(0, downloaded * 100 / total))
        return None

    def update_activity(self):
        if self.job:
            self.totals.set(format_totals(self.job))
        if not self.active:
            self.current_frame.pack_forget()
            self.transfer.pack_forget()
            return
        key, state = self.active
        self.current.set(f"{self.active_format.upper()} · {STATES[state]} · {self.job['catalog']['videos'][key]['title']}")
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
        if state == 'format':
            self.active_format = detail
            return
        if state == 'caption_wait':
            self.job['caption_retry_at'] = detail
            self.job['pause_reason'] = 'caption_limit'
            self.active = None
            self.progress = {}
        elif state in ACTIVE_STATES:
            self.active = key, state
            self.progress = detail or {}
        elif state == 'product':
            self.active = None
            self.progress = {}
            fmt, result = detail
            self.job['outputs'][key][fmt] = result
            self.job['queue'][key] = output_total(self.job['outputs'][key])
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
            self.paint_row(key)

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

    def video_detail(self, key, video, jobs):
        lines = [video['title'], f'Video ID: {key}']
        for fmt in FORMATS:
            job = jobs.get(fmt)
            if not job:
                continue
            output = outputs_for(job, key)[fmt]
            state = product_state(job, fmt, output['state'])
            timestamp = local_time(output.get('at'))
            setting = f" · {job.get('bitrate', 128)} kbps" if fmt == 'mp3' else ''
            if fmt == 'mp4':
                setting = f" · {job['quality']}"
            lines.append(f'{fmt.upper()}{setting} · {STATES[state]} · {timestamp}')
            if output.get('error'):
                lines.append(output['error'].removeprefix('unavailable: '))
            for track in output.get('tracks', []):
                source = 'tự động' if track['source'] == 'asr' else 'chính thức'
                lines.append(f"  {track['language']} · {source} · {STATES[track['state']]}")
                if track.get('error'):
                    lines.append(f"    {track['error']}")
        if not jobs:
            lines.append('Chưa có kết quả tải trong lịch sử.')
        return '\n'.join(lines)

    def show_video_details(self, event):
        key = self.table.focus() if event.keysym == 'Return' else self.table.identify_row(event.y)
        if key:
            self.show_video(key)

    def show_video_menu(self, event):
        key = self.table.identify_row(event.y)
        if key:
            self.table.focus(key)
            self.location_menu.delete(0, 'end')
            locations = self.downloaded_locations(key)
            for label, path in locations:
                self.location_menu.add_command(label=label, command=lambda path=path: self.reveal_download(path))
            self.video_menu.entryconfigure('Mở vị trí tệp', state='normal' if locations else 'disabled')
            try:
                self.video_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.video_menu.grab_release()

    def downloaded_locations(self, key):
        folder = self.folder.get().strip()
        if not folder or not Path(folder).is_dir():
            return []
        try:
            library = DownloadLibrary(folder)
            locations = []
            for fmt, job in self.row_jobs.get(key, {}).items():
                output = outputs_for(job, key)[fmt]
                if fmt == 'srt':
                    variants = [(f"SRT · {track['language']}" + (' · tự động' if track['source'] == 'asr' else ''),
                                 caption_suffix(track)) for track in output.get('tracks', [])
                                if track['state'] in SAVED_STATES]
                elif output['state'] in SAVED_STATES:
                    suffix = (library.video_suffix(key, job['quality']) if fmt == 'mp4'
                              else mp3_suffix(job.get('bitrate', 128)))
                    variants = [(fmt.upper(), suffix)]
                else:
                    continue
                for label, suffix in variants:
                    if library.status(key, suffix=suffix) != 'ready':
                        continue
                    locations_for_video = library.places(self.catalog, key, suffix)
                    archived = library.file(key, suffix)
                    path = next((path for path in locations_for_video if path.is_file() and path.samefile(archived)), archived)
                    locations.append((label, path))
            return locations
        except (OSError, ValueError) as error:
            self.status.set(f'Không đọc được vị trí tệp. {error}')
            return []

    def reveal_download(self, path):
        if not path.is_file():
            self.status.set('Tệp đã bị di chuyển hoặc xóa. Bấm Kiểm tra kho để cập nhật.')
            return
        try:
            if os.name == 'nt':
                subprocess.Popen(['explorer.exe', '/select,', str(path)])
            else:
                subprocess.Popen(['xdg-open', str(path.parent)])
        except OSError as error:
            self.status.set(f'Không mở được vị trí tệp. {error}')

    def show_video(self, key):
        if self.table.exists(key):
            messagebox.showinfo('Chi tiết tải', self.video_detail(key, self.catalog['videos'][key],
                                self.row_jobs.get(key, {})), parent=self)

    def show_history(self):
        if self.history_window and self.history_window.winfo_exists():
            self.history_window.lift()
            return
        window = self.history_window = tk.Toplevel(self)
        window.title('Lịch sử tải')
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
        for column, label, width in (('time', 'Bắt đầu', 170), ('source', 'Nguồn', 420),
                                     ('quality', 'Định dạng', 150)):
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
        videos = ttk.Treeview(frame, columns=('title', *FORMATS), show='headings', selectmode='browse')
        for column, label, width in (('title', 'Video', 410), *((fmt, fmt.upper(), 132) for fmt in FORMATS)):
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

        def snapshot_state(job, key, fmt, output):
            if not output:
                return '—'
            if self.downloading and job['id'] == self.job['id'] and self.active and (key, fmt) == (self.active[0], self.active_format):
                return STATES[self.active[1]]
            return STATES[product_state(job, fmt, output['state'])]

        def show_run(event=None):
            previous = videos.selection()
            videos.delete(*videos.get_children())
            job = selected_run()
            if not job:
                info.set('Chưa có lượt tải.')
                show_text('')
                return
            info.set(f"{format_totals(job)}\n{job['folder']}")
            show_text('Chọn video để xem Video ID và chi tiết kết quả.')
            for key in job['queue']:
                outputs = outputs_for(job, key)
                states = [snapshot_state(job, key, fmt, outputs.get(fmt)) for fmt in FORMATS]
                videos.insert('', 'end', iid=key, values=(job['catalog']['videos'][key]['title'], *states))
            if previous and videos.exists(previous[0]):
                videos.selection_set(previous[0])
                show_result()

        def show_result(event=None):
            job = selected_run()
            if job and videos.selection():
                key = videos.selection()[0]
                show_text(self.video_detail(key, job['catalog']['videos'][key], dict.fromkeys(outputs_for(job, key), job)))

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
                formats = job.get('formats', ['mp4'])
                label = ' + '.join(fmt.upper() for fmt in formats)
                runs.insert('', 'end', iid=job['id'], values=(local_time(job['created_at']), title, label))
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

    def download(self, only_selected=False, supplement=False):
        if self.process or not self.catalog or self.job and not self.job['cancelled'] and 'pending' in self.job['queue'].values():
            return
        if source_url(self.url.get()) != self.catalog['source']:
            return
        formats = tuple(fmt for fmt in FORMATS if self.format_vars[fmt].get())
        if not formats:
            self.status.set('Chọn ít nhất một định dạng.')
            return
        subtitle = SUBTITLES[self.caption_choice.get()]
        if 'srt' in formats and subtitle == 'other':
            subtitle = language_code(self.caption_language.get())
            if not subtitle:
                self.status.set('Nhập mã ngôn ngữ phụ đề, ví dụ ja, fr hoặc zh-Hant.')
                self.caption_entry.focus_set()
                return
        elif subtitle == 'other':
            subtitle = 'original'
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
        bitrate = int(self.bitrate.get())
        allow_auto = self.allow_auto.get()
        video_bytes, video_unknown = estimate_bytes([self.catalog['videos'][key] for key in ids
            if 'mp4' in formats and library.status(key, suffix=library.video_suffix(key, quality)) != 'ready'], quality)
        audio_bytes, audio_unknown = estimate_bytes([self.catalog['videos'][key] for key in ids
            if 'mp3' in formats and library.status(key, suffix=mp3_suffix(bitrate)) != 'ready'], None, bitrate)
        needed, unknown = video_bytes + audio_bytes, max(video_unknown, audio_unknown)
        free = shutil.disk_usage(folder).free
        estimate = f'{needed / MIB:,.0f} MB ước tính cho video và âm thanh' if needed else 'Ổ đĩa được kiểm tra trong khi tải'
        if unknown:
            estimate += ' · Có mục chưa rõ dung lượng'
        extra = '\nƯớc tính vượt chỗ trống hiện tại. App sẽ tạm dừng khi sắp đầy ổ.' if needed + RESERVE > free else ''
        action = 'Bổ sung tệp thiếu' if supplement else 'Tải từ YouTube'
        labels = ' + '.join(fmt.upper() for fmt in formats)
        if not messagebox.askyesno(action, f'{len(ids)} video · {labels}\n{folder}\n'
                                   f'{estimate}. Ổ còn {free / MIB:,.0f} MB.{extra}\n\n'
                                   'Chỉ tải nội dung bạn được phép lưu.', parent=self):
            return
        self.app.settings.data.update(download_source=self.catalog['source'], download_folder=str(folder), download_quality=quality,
                                      download_formats=list(formats), download_bitrate=bitrate, download_caption=subtitle,
                                      download_caption_auto=allow_auto)
        self.app.settings.save()
        self.job = self.job_store.start(folder, self.catalog, ids, quality, formats, bitrate, subtitle, allow_auto)
        self.older_jobs = [job for job in self.job_store.saved_runs(self.job) if job is not self.job]
        self.resume()

    def show_job_status(self, job):
        states = job['queue'].values()
        if job['cancelled']:
            self.status.set('Đã hủy các mục còn chờ. Xem kết quả trong Lịch sử tải.')
        elif 'pending' in states:
            reason = job.get('pause_reason')
            if reason == 'caption_limit' and self.caption_waiting():
                self.status.set(f"YouTube giới hạn phụ đề. Có thể tiếp tục SRT sau {local_time(job['caption_retry_at'])}.")
            else:
                self.status.set('Ổ đĩa sắp đầy. Dọn chỗ trống rồi bấm Tiếp tục.' if reason == 'space' else
                                'Còn video chờ tải. Bấm Tiếp tục để chạy phần còn lại.')
        elif any(state in RETRYABLE for state in states):
            self.status.set('Đã chạy hết hàng đợi. Chọn Cần kiểm tra và nhấp đúp vào video để xem lý do.')
        else:
            self.status.set('Đã hoàn tất hàng đợi. Kết quả được lưu trong Lịch sử tải.')

    def caption_waiting(self, selected=FORMATS):
        if not self.job or not self.job.get('caption_retry_at'):
            return False
        until = datetime.fromisoformat(self.job['caption_retry_at'])
        pending = {fmt for key in self.job['queue'] for fmt, result in outputs_for(self.job, key).items()
                   if fmt in selected and result['state'] == 'pending'}
        return pending == {'srt'} and until > datetime.now(timezone.utc)

    def resume(self, selected=FORMATS):
        if self.process or not self.job or self.job['cancelled']:
            return
        if self.caption_waiting(selected):
            self.show_job_status(self.job)
            return
        tools = self.tools()
        if not tools:
            return
        job = self.job_store.read()
        if 'outputs' not in job:
            job['outputs'] = {key: outputs_for(job, key) for key in job['queue']}
            job['formats'] = ['mp4']
        self.job = job
        self.catalog = job['catalog']
        self.url.set(self.catalog['source'])
        self.restore_options(job)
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
            self.finish_shutdown_option(result, cancelled)

        def work(process, log):
            return self.job_store.run(self.job_store.read(), process, tools, log, process.on_progress, selected)

        self.run('Đang xử lý hàng đợi. Nhấp đúp video để xem chi tiết.', work, done, download=True)

    def shutdown_option_changed(self):
        if not self.shutdown_enabled.get() and self.shutdown_timer is not None:
            self.cancel_shutdown()

    def finish_shutdown_option(self, job, cancelled):
        if os.name != 'nt' or not self.shutdown_enabled.get() or cancelled or job['cancelled']:
            return
        states = tuple(job['queue'].values())
        if not states or not all(state in SAVED_STATES for state in states):
            return
        self.shutdown_deadline = time.monotonic() + 60
        self.shutdown_notice.pack(anchor='w', pady=(4, 0))
        self.shutdown_tick()

    def shutdown_tick(self):
        seconds = max(0, int(self.shutdown_deadline - time.monotonic() + 0.999))
        if seconds:
            self.shutdown_text.set(f'Đã tải xong. Máy sẽ tắt sau {seconds} giây.')
            self.shutdown_timer = self.after(250, self.shutdown_tick)
            return
        self.shutdown_timer = None
        self.cancel_shutdown()
        if self.process or self.app.busy:
            self.status.set('Đã hủy tắt máy vì ứng dụng còn tác vụ đang chạy.')
            return
        try:
            subprocess.Popen(['shutdown.exe', '/s', '/t', '0'], creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as error:
            self.status.set(f'Không thể tắt máy. {error}')

    def cancel_shutdown(self):
        if self.shutdown_timer is not None:
            self.after_cancel(self.shutdown_timer)
            self.shutdown_timer = None
        self.shutdown_enabled.set(False)
        self.shutdown_notice.pack_forget()

    def restore_options(self, job):
        self.quality.set(job['quality'])
        for fmt, var in self.format_vars.items():
            var.set(fmt in job.get('formats', ['mp4']))
        self.bitrate.set(str(job.get('bitrate', 128)))
        self.set_caption_choice(job.get('subtitle', 'original'))
        self.allow_auto.set(job.get('allow_auto', True))
        self.show_format_options()

    def retry(self, selected=FORMATS):
        if self.process or not self.job or self.job['cancelled']:
            return
        self.job_store.retry(self.job, selected)
        self.resume(selected)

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
            self.status.set('Chọn thư mục kho cần kiểm tra.')
            return
        catalog = self.catalog

        def work(process, log):
            library = DownloadLibrary(path)
            counts = Counter()
            statuses = {}
            records = [(key, '.mp4') for key in library.records]
            records.extend((key, suffix) for key, products in library.products['files'].items() for suffix in products)
            priority = {'existing': 0, 'missing': 1, 'damaged': 2}
            for key, suffix in records:
                if process.cancelled.is_set():
                    break
                fmt = suffix.rsplit('.', 1)[-1]
                state = library.status(key, verify=True, suffix=suffix)
                counts[state] += 1
                result = 'existing' if state == 'ready' else state
                if state != 'ready':
                    log(f'{key}{suffix}: ' + ('tệp thiếu hoặc đã di chuyển' if state == 'missing' else 'tệp đã thay đổi hoặc hư hỏng'))
                elif catalog and key in catalog['videos']:
                    record = library.product_record(key, suffix)
                    for place in library.places(catalog, key, suffix):
                        if not place.is_file():
                            counts['missing_view'] += 1
                            if result == 'existing':
                                result = 'missing'
                            log(f'Thiếu: {place}')
                        elif not place.samefile(library.file(key, suffix)) and (place.stat().st_size != record['size']
                                                                                 or fingerprint(place) != record['sha256']):
                            counts['damaged_view'] += 1
                            result = 'damaged'
                            log(f'Tệp đã thay đổi: {place}')
                if priority[result] >= priority[statuses.get((key, fmt), 'existing')]:
                    statuses[key, fmt] = result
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
                self.update_buttons()
                if self.job and self.job.get('pause_reason') == 'caption_limit':
                    self.show_job_status(self.job)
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
        self.cancel_shutdown()
        if any(source.get('hours') for source in self.sources.values()):
            self.withdraw()
        else:
            self.destroy()

    def destroy(self):
        self.cancel_shutdown()
        self.after_cancel(self.drain_timer)
        self.after_cancel(self.schedule_timer)
        super().destroy()
