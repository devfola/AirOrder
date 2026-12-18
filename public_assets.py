"""Assets for the local desks, recorded evidence and browser practice bookings."""
from pathlib import Path
import re
from urllib.parse import urlsplit

PUBLIC_ORIGIN = "https://airorder.pages.dev"

WEB = Path(__file__).resolve().parent / 'web'
ASSETS = {
    'stations.json': 'application/json; charset=utf-8',
    'connect.js': 'text/javascript; charset=utf-8',
    'window.js': 'text/javascript; charset=utf-8',
    'monitor.js': 'text/javascript; charset=utf-8',
    'app.js': 'text/javascript; charset=utf-8',
    'studio.js': 'text/javascript; charset=utf-8',
    'listener.js': 'text/javascript; charset=utf-8',
    'style.css': 'text/css; charset=utf-8',
    'share.png': 'image/png',
    'listener.webp': 'image/webp',
    'brand/mark.svg': 'image/svg+xml',
    'brand/wordmark.svg': 'image/svg+xml',
    'brand/Barlow-Regular.ttf': 'font/ttf',
    'brand/Barlow-SemiBold.ttf': 'font/ttf',
    'brand/BarlowCondensed-Bold.ttf': 'font/ttf',
    'brand/Barlow-OFL.txt': 'text/plain; charset=utf-8',
    'brand/BarlowCondensed-OFL.txt': 'text/plain; charset=utf-8',
}


def public_page(content, origin):
    """Only a bare public origin may enter share tags. Never use a request URL."""
    if not re.fullmatch(r'https?://[a-zA-Z0-9.-]+(?::[0-9]+)?/?', origin):
        raise ValueError("Use an http(s) origin without a path, credentials, query or fragment.")
    url = urlsplit(origin)
    if not url.hostname or url.port == 0:
        raise ValueError("Invalid public origin.")
    return content.replace(PUBLIC_ORIGIN.encode(), origin.rstrip('/').encode())


def copy_interface(destination, origin=PUBLIC_ORIGIN):
    for name in ('index.html', *ASSETS):
        content = (WEB / name).read_bytes()
        if name == 'index.html':
            content = public_page(content, origin)
            content = content.replace(b'<body>', b'<body data-mode="replay">', 1)
            content = content.replace(b'<script defer src="./app.js"></script>',
                                      b'<script defer src="./studio.js"></script>\n  <script defer src="./app.js"></script>')
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
