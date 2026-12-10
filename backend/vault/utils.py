import mimetypes
import os
import unicodedata

DEFAULT_FILE_TYPE = 'application/octet-stream'

# Pin common types so detection doesn't depend on the host's /etc/mime.types.
COMMON_TYPES = {
    '.txt': 'text/plain', '.csv': 'text/csv', '.json': 'application/json', '.md': 'text/markdown',
    '.pdf': 'application/pdf', '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif',
    '.webp': 'image/webp', '.svg': 'image/svg+xml', '.mp4': 'video/mp4', '.mp3': 'audio/mpeg',
    '.zip': 'application/zip', '.gz': 'application/gzip', '.tar': 'application/x-tar',
    '.exe': 'application/x-msdownload',
}
for _ext, _type in COMMON_TYPES.items():
    mimetypes.add_type(_type, _ext)


def sanitize_name(name):
    """Strip control characters and path components; never empty.

    Control characters (CR/LF, NUL, ...) would break the Content-Disposition
    header of every later download.
    """
    name = ''.join(ch for ch in (name or '') if unicodedata.category(ch) != 'Cc')
    name = os.path.basename(name.replace('\\', '/')).strip()
    if name in ('', '.', '..'):
        return 'unnamed'
    return name[:255]


def detect_file_type(filename, client_type=None):
    guessed, _ = mimetypes.guess_type(filename)
    return (guessed or client_type or DEFAULT_FILE_TYPE)[:100]


def numbered_name(name, n):
    """'report.pdf', 2 -> 'report (2).pdf' (Dropbox-style conflict copy)."""
    stem, ext = os.path.splitext(name)
    if not stem:
        stem, ext = ext, ''
    suffix = f' ({n})'
    return (stem[:255 - len(suffix) - len(ext)] + suffix + ext)
