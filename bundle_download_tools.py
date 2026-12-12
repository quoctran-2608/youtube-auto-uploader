"""Stage the pinned Windows x64 tools in the portable app distribution."""
from hashlib import file_digest
from pathlib import Path
import shutil
import subprocess
from urllib.request import urlopen
from zipfile import ZipFile


ASSETS = (
    ('yt-dlp/yt-dlp', '2026.12.06', 'yt-dlp.exe',
     'ac8abef21e2c2a6a341cff7969b05497aad40390b22beb5ab1bd1cdcf8792df5'),
    ('GyanD/codexffmpeg', '9.1', 'ffmpeg-9.1-essentials_build.zip',
     'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd'),
    ('denoland/deno', 'v2.9.9', 'deno-x86_64-pc-windows-msvc.zip',
     'efdeb5d780faba02b4af2dddaaae6b360c188f97f0e43774df56e0240b7aeade'),
)


def stage_download_tools(destination, cache):
    destination.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    for repo, tag, asset, expected in ASSETS:
        file = cache / asset
        if not file.is_file():
            subprocess.run(['gh', 'release', 'download', tag, '--repo', repo,
                            '--pattern', asset, '--dir', str(cache.resolve())], check=True)
        with file.open('rb') as contents:
            if file_digest(contents, 'sha256').hexdigest() != expected:
                raise ValueError(f'SHA-256 không khớp: {asset}. Kiểm tra tệp trong {cache}.')
    shutil.copyfile(cache / ASSETS[0][2], destination / 'yt-dlp.exe')
    for asset, members in (
        (ASSETS[1][2], {
            'ffmpeg-9.1-essentials_build/bin/ffmpeg.exe': 'ffmpeg.exe',
            'ffmpeg-9.1-essentials_build/bin/ffprobe.exe': 'ffprobe.exe',
            'ffmpeg-9.1-essentials_build/LICENSE': 'FFmpeg-LICENSE.txt',
            'ffmpeg-9.1-essentials_build/README.txt': 'FFmpeg-README.txt',
        }),
        (ASSETS[2][2], {'deno.exe': 'deno.exe'}),
    ):
        with ZipFile(cache / asset) as archive:
            for member, name in members.items():
                with archive.open(member) as src, (destination / name).open('wb') as output:
                    shutil.copyfileobj(src, output)
    for repo, tag, name, output in (
        ('yt-dlp/yt-dlp', '2026.12.06', 'LICENSE', 'yt-dlp-LICENSE.txt'),
        ('yt-dlp/yt-dlp', '2026.12.06', 'THIRD_PARTY_LICENSES.txt', 'yt-dlp-THIRD_PARTY_LICENSES.txt'),
        ('denoland/deno', 'v2.9.9', 'LICENSE.md', 'Deno-LICENSE.md'),
    ):
        with urlopen(f'https://raw.githubusercontent.com/{repo}/{tag}/{name}', timeout=30) as response:
            (destination / output).write_bytes(response.read())
