"""Build a source-only ZIP; never walks local credentials, videos or environments."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
FILES = ['app.py', 'core.py', 'storage.py', 'youtube_client.py', 'upload_queue.py', 'diagnostics.py', 'folder_playlists.py', 'config.json',
         'metadata.csv', 'README.md', 'START.bat', 'requirements.txt',
         'requirements-lock.txt', '.gitignore', 'package_app.py',
         'SHARING.md', 'README_FIRST.txt', 'build_windows.py', 'requirements-build.txt', 'smoke_check.py',
         'tests/__init__.py', 'tests/test_core.py', 'tests/test_youtube.py', 'tests/test_app.py', 'tests/test_queue.py', 'tests/test_diagnostics.py',
         'tests/test_folder_playlists.py', 'media_download.py', 'media_library.py', 'media_subtitles.py', 'download_window.py',
         'tests/test_media_download.py', 'tests/test_media_library.py', 'tests/test_multiformat.py',
         'bundle_download_tools.py', 'DOWNLOAD_TOOLS.md']


def package():
    for name in FILES:
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f'Missing or unsafe source file: {name}')
    destination = ROOT / 'dist' / 'youtube-auto-uploader-v0.12.0.zip'
    destination.parent.mkdir(exist_ok=True)
    with ZipFile(destination, 'w', ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(ROOT / name, f'youtube-auto-uploader-v0.12.0/{name}')
    return destination


if __name__ == '__main__':
    print(package())
