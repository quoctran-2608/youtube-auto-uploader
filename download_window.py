"""The public YouTube downloader window, independent of the upload queue."""
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from media_download import MediaProcess, PACKAGES, source_url, tool_path


class DownloadWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title('Tải MP4 từ YouTube')
        self.geometry('860x670')
        self.minsize(680, 530)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.process = None
        self.events = queue.Queue()
        self.videos = {}
        self.source = ''
        self.url = tk.StringVar(value=app.settings.data.get('download_source', ''))
        self.folder = tk.StringVar(value=app.settings.data.get('download_folder', ''))
        self.status = tk.StringVar()
        self.summary = tk.StringVar(value='Quét kênh hoặc playlist để xem trước danh sách video.')

        panel = ttk.Frame(self, padding=14)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='Link kênh hoặc playlist YouTube').pack(anchor='w')
        ttk.Entry(panel, textvariable=self.url).pack(fill='x', pady=(4, 10))
        ttk.Label(panel, text='Thư mục lưu MP4').pack(anchor='w')
        folder_bar = ttk.Frame(panel)
        folder_bar.pack(fill='x', pady=(4, 9))
        ttk.Entry(folder_bar, textvariable=self.folder).pack(side='left', fill='x', expand=True)
        ttk.Button(folder_bar, text='Chọn thư mục…', command=self.choose_folder).pack(side='left', padx=(8, 0))
        actions = ttk.Frame(panel)
        actions.pack(fill='x')
        self.install_button = ttk.Button(actions, text='Cài công cụ tải…', command=self.install)
        self.scan_button = ttk.Button(actions, text='Quét danh sách', command=self.scan)
        self.download_button = ttk.Button(actions, text='Tải tất cả MP4…', command=self.download)
        self.stop_button = ttk.Button(actions, text='Dừng', command=self.stop)
        for button in (self.install_button, self.scan_button, self.download_button, self.stop_button):
            button.pack(side='left', padx=(0, 7))
        ttk.Label(panel, textvariable=self.summary, wraplength=780).pack(fill='x', pady=(10, 5))
        list_frame = ttk.Frame(panel)
        list_frame.pack(fill='both', expand=True)
        self.table = ttk.Treeview(list_frame, columns=('title', 'id'), show='headings', height=8)
        self.table.heading('title', text='Video đã quét')
        self.table.heading('id', text='Video ID')
        self.table.column('id', width=145, stretch=False)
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
        self.update_buttons()
        self.after(100, self.drain)

    def update_buttons(self):
        busy = self.process is not None
        self.install_button.configure(state='disabled' if busy else 'normal')
        self.scan_button.configure(state='disabled' if busy else 'normal')
        try:
            matches = source_url(self.url.get()) == self.source
        except ValueError:
            matches = False
        self.download_button.configure(state='normal' if not busy and self.videos and matches else 'disabled')
        self.stop_button.configure(state='normal' if busy and not self.process.cancelled.is_set() else 'disabled')

    def choose_folder(self):
        folder = filedialog.askdirectory(title='Chọn thư mục đích cho MP4', initialdir=self.folder.get() or None, parent=self)
        if folder:
            self.folder.set(folder)

    def tools(self):
        tools = {name: tool_path(name) for name in PACKAGES}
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
        self.after(100, self.drain)

    def install(self):
        winget = tool_path('winget')
        if not winget:
            self.status.set('Không thấy WinGet. Cài Trình cài đặt ứng dụng của Microsoft hoặc cài yt-dlp, FFmpeg và Deno rồi mở lại app.')
            return
        if not messagebox.askokcancel('Cài công cụ tải MP4',
            'WinGet sẽ cài yt-dlp, FFmpeg và Deno còn thiếu từ kho winget, đồng thời chấp nhận điều khoản cài đặt của các gói đó.', parent=self):
            return

        def work(process, log):
            for name, package in PACKAGES.items():
                if process.cancelled.is_set() or tool_path(name):
                    continue
                log(f'Đang cài {name}…')
                code = process.run([winget, 'install', '--id', package, '--exact', '--source', 'winget',
                                    '--accept-source-agreements', '--accept-package-agreements', '--disable-interactivity'], log)
                if code and not tool_path(name):
                    log(f'Không hoàn tất cài {name} (mã {code}).')

        def done(_, cancelled):
            if cancelled:
                self.status.set('Đã dừng thiết lập. Có thể bấm Cài công cụ tải… để tiếp tục phần còn thiếu.')
            elif self.tools():
                self.status.set('Công cụ đã sẵn sàng. Bấm Quét danh sách.')

        self.run('Đang thiết lập công cụ tải…', work, done)

    def scan(self):
        try:
            source = source_url(self.url.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        tools = self.tools()
        if not tools:
            return
        self.source = ''
        self.videos = {}
        self.table.delete(*self.table.get_children())
        self.summary.set('Đang đọc danh sách video…')

        def done(result, cancelled):
            code, videos, skipped = result
            if cancelled or code:
                self.summary.set(f'Quét chưa hoàn tất · đọc được {len(videos)} video.')
                self.status.set('Quét lại để có danh sách đầy đủ. Xem chi tiết bên dưới.')
                return
            self.source, self.videos = source, videos
            for key, title in videos.items():
                self.table.insert('', 'end', values=(title, key))
            self.summary.set(f'{len(videos)} video tìm thấy' + (f' · {skipped} mục bỏ qua khi quét' if skipped else ''))
            self.status.set('Chọn thư mục lưu và bấm Tải tất cả MP4…' if videos else 'Nguồn này không có video khả dụng trong kết quả quét.')
            self.update_buttons()

        self.run('Đang quét YouTube…', lambda process, log: process.scan(tools, source, log), done)

    def download(self):
        if self.process or not self.videos:
            return
        try:
            if source_url(self.url.get()) != self.source:
                return
        except ValueError:
            return
        path = self.folder.get().strip()
        if not path or not Path(path).is_dir():
            self.status.set('Chọn thư mục lưu đang tồn tại.')
            return
        folder = Path(path).resolve()
        tools = self.tools()
        if not tools or not messagebox.askyesno('Tải MP4',
            f'Tải tối đa {len(self.videos)} video đã quét vào thư mục:\n{folder}\n\nChỉ tải nội dung bạn được phép lưu.', parent=self):
            return
        self.app.settings.data.update(download_source=self.source, download_folder=str(folder))
        self.app.settings.save()
        videos = self.videos.copy()

        def done(result, cancelled):
            code, completed, skipped, remaining = result
            heading = 'Đã dừng' if cancelled else 'Đã chạy xong' if not remaining and not code else 'Tải chưa hoàn tất'
            self.status.set(f'{heading}. {completed} MP4 · {skipped} mục đã ghi nhận trước đó · {remaining} mục chưa lưu trong lượt này. Xem nhật ký bên dưới.')

        self.run('Đang tải MP4. Có thể dừng và chạy lại với cùng thư mục.',
                 lambda process, log: process.download(tools, folder, videos, log), done)

    def stop(self):
        if self.process:
            self.process.cancelled.set()
            self.status.set('Đang dừng…')
            self.update_buttons()

    def close(self):
        if self.process:
            self.status.set('Bấm Dừng và đợi tác vụ dừng trước khi đóng cửa sổ.')
            return
        self.destroy()
