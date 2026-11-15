"""Bounded HTTPS downloads and PDF page rasterization, without OCR."""

from io import BytesIO
from pathlib import Path
from threading import RLock
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image, UnidentifiedImageError
import pypdfium2 as pdfium

from .catalog import ContractError

_PDF_LOCK = RLock()

MAX_FILE_BYTES = 10_000_000
MAX_TOTAL_BYTES = 60_000_000
MAX_PAGES = 40
MAX_PIXELS = 40_000_000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def approved_url(url, domain):
    root = "https://" + domain.strip().removeprefix("https://").rstrip("/")
    absolute = urljoin(root + "/", url)
    parsed = urlsplit(absolute)
    portal_host = urlsplit(root).hostname
    if (
        parsed.scheme != "https"
        or parsed.hostname not in (portal_host, "cdn-ru.bitrix24.ru")
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise ContractError("Ссылка файла не относится к разрешённому порталу")
    return absolute


def download(url, domain):
    current = approved_url(url, domain)
    opener = build_opener(NoRedirect())
    from urllib.error import HTTPError

    try:
        for _ in range(4):
            try:
                response = opener.open(
                    Request(current, headers={"Accept": "image/*,application/pdf"}), timeout=20
                )
            except HTTPError as exc:
                if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                    current = approved_url(urljoin(current, exc.headers["Location"]), domain)
                    continue
                raise ContractError("Не удалось скачать файл. Обновите карточку.") from exc
            with response:
                content = response.read(MAX_FILE_BYTES + 1)
                if len(content) > MAX_FILE_BYTES:
                    raise ContractError("Размер одного приложения не должен превышать 10 МБ")
                return content
        raise ContractError("Слишком много перенаправлений при скачивании файла")
    except ContractError:
        raise
    except Exception as exc:
        raise ContractError("Файл недоступен для скачивания") from exc


def check_image(raw):
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in ("JPEG", "PNG") or image.width * image.height > MAX_PIXELS:
                raise ContractError("Поддерживаются JPG, PNG и PDF в пределах размера страницы")
            format_name = image.format
            image.verify()
            return format_name
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ContractError("Приложение не является допустимым изображением или PDF") from exc


def pdf_pages(raw, directory, prefix, preview=False):
    try:
        with _PDF_LOCK, pdfium.PdfDocument(raw) as document:
            if not 1 <= len(document) <= MAX_PAGES:
                raise ContractError("В PDF допускается от 1 до 40 страниц")
            pages = []
            for index in range(1 if preview else len(document)):
                page = document[index]
                try:
                    width, height = page.get_size()
                    scale = min(2, (MAX_PIXELS / max(width * height, 1)) ** 0.5)
                    bitmap = page.render(scale=scale)
                    try:
                        image = bitmap.to_pil()
                        path = directory / f"{prefix}-{index + 1}.png"
                        image.save(path)
                    finally:
                        bitmap.close()
                    pages.append(path)
                finally:
                    page.close()
            return pages
    except ContractError:
        raise
    except Exception as exc:
        raise ContractError("Не удалось прочитать PDF-приложение") from exc


def materialize(raw, directory, prefix):
    if raw.startswith(b"%PDF-"):
        return pdf_pages(raw, directory, prefix)
    fmt = check_image(raw)
    path = directory / (prefix + (".png" if fmt == "PNG" else ".jpg"))
    path.write_bytes(raw)
    return [path]


def preview(raw, directory):
    if raw.startswith(b"%PDF-"):
        return pdf_pages(raw, directory, "preview", preview=True)[0].read_bytes(), "image/png"
    fmt = check_image(raw)
    return raw, "image/png" if fmt == "PNG" else "image/jpeg"
