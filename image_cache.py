import hashlib
import os
import tempfile
from pathlib import Path

import requests

import wiki_images


MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _cache_directory():
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "Perekup" / "images"


def cache_image(url, cache_dir=None):
    if not wiki_images.is_public_image_url(url):
        raise ValueError("Image URL is not from the verified public clothing-image CDN.")
    directory = Path(cache_dir) if cache_dir else _cache_directory()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (hashlib.sha256(url.encode("utf-8")).hexdigest() + ".webp")
    if target.is_file() and 0 < target.stat().st_size <= MAX_IMAGE_BYTES:
        return str(target)

    response = requests.get(url, timeout=15, headers={"User-Agent": "Perekup/0.1"}, stream=True)
    try:
        response.raise_for_status()
        if not wiki_images.is_public_image_url(response.url):
            raise ValueError("Image request redirected outside the verified public CDN.")
        if not response.headers.get("Content-Type", "").lower().startswith("image/"):
            raise ValueError("The public clothing-image URL did not return an image.")

        chunks = []
        size = 0
        for chunk in response.iter_content(64 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_IMAGE_BYTES:
                raise ValueError("The clothing image exceeds the 5 MiB cache limit.")
            chunks.append(chunk)
        content = b"".join(chunks)
    finally:
        response.close()
    if len(content) < 12 or content[:4] != b"RIFF" or content[8:12] != b"WEBP":
        raise ValueError("The public clothing-image response is not a valid WebP file.")

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".image-", suffix=".tmp", delete=False) as temp:
            temp.write(content)
            temp_path = temp.name
        os.replace(temp_path, target)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)
    return str(target)
