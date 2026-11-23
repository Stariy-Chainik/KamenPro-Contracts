"""Loopback-only development harness; never included in Django or deployment."""
import argparse
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from io import BytesIO
import tempfile
from PIL import Image
from pathlib import Path
import secrets
import time
from urllib.parse import parse_qs, urlsplit

from .engine import build_archive, payment_from_fields
from backends.python.django.contracts.card_fields import iso_date
from backends.python.django.contracts.payment_rules import display_terms
from backends.python.django.contracts.payment_rules import check_card_payment
from backends.python.django.contracts.definitions import definition, template_choices
from backends.python.django.contracts.materials import material_code
from backends.python.django.contracts.catalog import ContractError


def encode(value):
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode()


class LocalServer(HTTPServer):
    def __init__(self, address, private_dir, origin, live=None):
        super().__init__(address, Handler)
        self.private = private_dir.resolve()
        self.origin = origin
        self.secret = secrets.token_bytes(32)
        self.config = json.loads((self.private / 'card.json').read_text())
        catalog_path = self.private / 'catalog.json'
        self.catalog = json.loads(catalog_path.read_text()) if catalog_path.exists() else {'templates': [{'id': 'preliminary-acrylic', 'variants': {variant: f'variant-{variant}.docx' for variant in ('1','2') if (self.private / f'variant-{variant}.docx').is_file()}}]}
        self.assets = {str(i): self.private / 'assets' / name for i, name in enumerate(self.config['attachments'])}
        self.library = {f'scheme-{i}': path for i, path in enumerate(sorted((self.private / 'schemes').glob('*.jpg')))}
        self.scheme_ids = {key for key, path in self.assets.items() if path.name in self.config.get('scheme_attachment_names', [])} | set(self.library)
        self.assets.update(self.library)
        self.executive_ids = {key for key, path in self.assets.items() if path.name in self.config.get('executive_attachment_names', [])}
        self.uploads = tempfile.TemporaryDirectory(prefix='kamenpro-executive-')
        self.live = live
        self.live_files = None
        self.asset_names = {}
        self.read_at = self.config.get('read_at', '')

    def load_live_card(self, identifier):
        from backends.python.django.contracts.catalog import ContractError
        from backends.python.django.contracts.files import MAX_TOTAL_BYTES, MAX_PAGES, download, materialize
        from backends.python.django.contracts.reader import CardReader
        if not self.live:
            raise ContractError('Чтение Битрикса не подключено. Доступен сохранённый пример.', 503)
        reader = CardReader(self.live)
        card, remote_assets = reader.load(identifier)
        folder = tempfile.TemporaryDirectory(prefix='kamenpro-card-')
        assets, names, executives = {}, {}, set()
        total = 0
        try:
            for index, asset in enumerate(remote_assets.values()):
                raw = self.live.download(asset['url']) if hasattr(self.live, 'download') else download(asset['url'], self.live.domain)
                total += len(raw)
                if total > MAX_TOTAL_BYTES:
                    raise ContractError('Общий размер приложений превышает 60 МБ')
                pages = materialize(raw, Path(folder.name), f'file-{index}')
                for page_index, path in enumerate(pages):
                    key = f'card-{identifier}-{index}-{page_index}'
                    assets[key] = path
                    names[key] = asset['name'] + (f' · {page_index + 1}' if len(pages) > 1 else '')
                    if asset['role'] == 'executive':
                        executives.add(key)
                if len(assets) > MAX_PAGES:
                    raise ContractError('В договор допускается не больше 40 страниц приложений')
            recheck, _ = CardReader(self.live).load(identifier)
            if card['revision'] != recheck['revision']:
                raise ContractError('Карточка изменилась во время загрузки. Загрузите её ещё раз.', 409)
        except Exception:
            folder.cleanup()
            raise
        # Replace the loaded card only after every read/download succeeds.
        if self.live_files:
            self.live_files.cleanup()
        self.uploads.cleanup()
        self.uploads = tempfile.TemporaryDirectory(prefix='kamenpro-executive-')
        self.live_files = folder
        self.assets = {**assets, **self.library}
        self.asset_names = names
        self.executive_ids = executives
        self.scheme_ids = set(self.library)
        self.config = {'fields': {k: v for k, v in card.items() if k != 'attachments'}}
        self.read_at = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

    def server_close(self):
        self.uploads.cleanup()
        if self.live_files:
            self.live_files.cleanup()
        super().server_close()

    def token(self):
        header = encode(b'{"alg":"HS256","typ":"JWT"}')
        body = encode(json.dumps({'aud': 'local-contracts', 'exp': int(time.time()) + 3600}).encode())
        sig = encode(hmac.new(self.secret, f'{header}.{body}'.encode(), hashlib.sha256).digest())
        return f'{header}.{body}.{sig}'

    def valid_token(self, token):
        try:
            header, body, sig = token.split('.')
            expected = encode(hmac.new(self.secret, f'{header}.{body}'.encode(), hashlib.sha256).digest())
            payload = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
            return hmac.compare_digest(sig, expected) and payload.get('aud') == 'local-contracts' and payload['exp'] > time.time()
        except (ValueError, KeyError, TypeError):
            return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log request bodies, passports, file URLs, or tokens.

    def send(self, status, body, content_type='application/json'):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        # Host check also prevents DNS rebinding. No CORS headers are granted.
        if self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
            self.send(403, {'error': 'Local access only'})
            return False
        if self.command == 'POST' and self.headers.get('Origin') != self.server.origin:
            self.send(403, {'error': 'Invalid origin'})
            return False
        return True

    def authenticated(self):
        token = self.headers.get('Authorization', '').removeprefix('Bearer ')
        if not self.server.valid_token(token):
            self.send(401, {'error': 'Перезапустите локальную сессию'})
            return False
        return True

    def do_GET(self):
        if not self.allowed() or not self.authenticated():
            return
        path = urlsplit(self.path).path
        if path == '/local-contracts/card':
            card = dict(self.server.config['fields'])
            card['date'] = iso_date(card.get('date'))
            card.pop('address', None)
            card['payment_terms'] = display_terms(card.get('payment_terms', ''))
            card['scheme'] = payment_from_fields(card)
            card['passport_pending'] = False
            card.setdefault('contacts', [])
            card.setdefault('default_contact_id', None)
            card['material_code'] = material_code(card.get('material', ''))
            card.setdefault('material_status', 'resolved' if card.get('material') else 'unresolved' if 'material' in card.get('lookup_warnings', []) else 'empty')
            card.update(template_choices(self.server.catalog['templates'], card['material_code'], card.get('delivery_type', ''), card['scheme']))
            card['attachments'] = [{'id': key, 'name': self.server.asset_names.get(key, value.name), 'role': 'scheme' if key in self.server.scheme_ids else 'executive' if key in self.server.executive_ids else 'attachment'} for key, value in self.server.assets.items() if key not in self.server.library]
            card['schemes'] = [{'id': key, 'name': value.name, 'role': 'scheme', 'material': 'acrylic' if 'Акрил' in value.name else 'quartz'} for key, value in self.server.library.items()]
            card['read_at'] = self.server.read_at
            self.send(200, card)
        elif path == '/local-contracts/status':
            live = self.server.live
            self.send(200, {'live': live is not None, 'portal': live.domain if live else '',
                            'employee': live.b24_user_id if live else None})
        elif path == '/local-contracts/cards':
            try:
                if not self.server.live:
                    self.send(503, {'error': 'Чтение Битрикса не подключено'})
                    return
                from backends.python.django.contracts.reader import CardReader
                query = parse_qs(urlsplit(self.path).query)
                before = query.get('before', [None])[0]
                before = int(before) if before is not None else None
                result = CardReader(self.server.live).list_cards(self.server.live.category_id, before)
                self.send(200, result)
            except Exception:
                self.send(400, {'error': 'Не удалось загрузить список. Проверьте подключение и повторите.'})
        elif path.startswith('/local-contracts/assets/'):
            asset = self.server.assets.get(path.rsplit('/', 1)[-1])
            if not asset or not asset.is_file():
                self.send(404, {'error': 'Файл не найден'})
            else:
                mime = 'image/png' if asset.suffix.lower() == '.png' else 'image/jpeg'
                self.send(200, asset.read_bytes(), mime)
        else:
            self.send(404, {'error': 'Not found'})

    def do_POST(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        if path == '/local-contracts/session':
            self.send(200, {'token': self.server.token()})
            return
        if not self.authenticated():
            return
        if path == '/local-contracts/customer':
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 2048:
                    raise ValueError()
                supplied = json.loads(self.rfile.read(size))
                if not self.server.live or supplied.get('revision') != self.server.config['fields'].get('revision'):
                    raise ContractError('Сначала загрузите выбранную карточку', 409, code='card_changed')
                from backends.python.django.contracts.reader import CardReader
                from backends.python.django.contracts import customer
                result = customer.load(CardReader(self.server.live), self.server.config['fields']['source_id'],
                                       supplied.get('contact_id'), supplied.get('requisite_id', 0))
                self.send(200, result)
            except ContractError as exc:
                self.send(exc.status, {'error': str(exc), 'code': exc.code or 'customer_failed'})
            except Exception:
                self.send(400, {'error': 'Не удалось прочитать реквизиты заказчика'})
            return
        if path == '/local-contracts/load':
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 128:
                    raise ValueError()
                identifier = json.loads(self.rfile.read(size))['id']
                if type(identifier) is not int or not 0 < identifier <= 2147483647:
                    raise ValueError()
                self.server.load_live_card(identifier)
                self.send(200, {'loaded': identifier})
            except ContractError as exc:
                self.send(exc.status, {'error': str(exc)})
            except Exception:
                self.send(400, {'error': 'Карточка или её файлы недоступны. Проверьте ID и повторите загрузку.'})
            return
        if path == '/local-contracts/executive':
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 15000000:
                    raise ValueError()
                payload = json.loads(self.rfile.read(size))
                raw = base64.b64decode(payload['data'], validate=True)
                with Image.open(BytesIO(raw)) as image:
                    if image.format not in ('JPEG', 'PNG') or image.width * image.height > 40000000:
                        raise ValueError()
                    image.verify()
                key = 'exec-' + secrets.token_hex(8)
                suffix = '.png' if raw.startswith(b'\x89PNG') else '.jpg'
                target = Path(self.server.uploads.name) / (key + suffix)
                target.write_bytes(raw)
                self.server.assets[key] = target
                self.server.executive_ids.add(key)
                self.send(200, {'id': key, 'name': Path(str(payload.get('name', 'Исполнительный чертёж'))).name[:200], 'role': 'executive'})
            except Exception:
                self.send(400, {'error': 'Для пробы загрузите исполнительный чертёж в JPG или PNG до 10 МБ'})
            return
        if path != '/local-contracts/generate':
            self.send(404, {'error': 'Not found'})
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if size <= 0 or size > 32768:
                raise ValueError('Некорректный размер запроса')
            data = json.loads(self.rfile.read(size))
            if self.server.live and data.get('revision') != self.server.config['fields'].get('revision'):
                raise ValueError('Сначала загрузите выбранную карточку')
            if self.server.live_files:
                from backends.python.django.contracts.reader import CardReader
                current, _ = CardReader(self.server.live).load(self.server.config['fields']['source_id'])
                if current['revision'] != data.get('revision'):
                    self.send(409, {'code': 'stale_card', 'error': 'Карточка изменилась. Загрузите её заново.'})
                    return
            snapshot = self.server.config['fields']
            check_card_payment({**snapshot, 'scheme': payment_from_fields(snapshot)}, data)
            ids = data.get('attachment_ids')
            if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
                raise ValueError('Выберите приложения без повторов')
            if any(key not in self.server.assets for key in ids):
                raise ValueError('Неизвестное приложение')
            entry = next((entry for entry in self.server.catalog['templates'] if entry['id'] == data.get('template')), None)
            if not entry:
                raise ValueError('Выбранный шаблон недоступен')
            selected_definition = definition(entry['id'], card_material=material_code(snapshot.get('material', '')))
            passport_pending = selected_definition['customer_type'] == 'company'
            if self.server.live and not passport_pending:
                from backends.python.django.contracts import customer
                from backends.python.django.contracts.reader import CardReader
                customer.check_selection(CardReader(self.server.live), self.server.config['fields']['source_id'], data)
            selected_schemes = set(ids) & self.server.scheme_ids
            if data.get('product') == 'window':
                if not data.get('scheme_id') or selected_schemes != {data['scheme_id']}:
                    raise ValueError('Для подоконников выберите одну схему')
                library_scheme = self.server.library.get(data['scheme_id'])
                if library_scheme:
                    material = 'acrylic' if 'Акрил' in library_scheme.name else 'quartz'
                    if material != selected_definition['material']:
                        raise ValueError('Выберите схему для материала шаблона')
            elif selected_schemes:
                raise ValueError('Схемы применяются только к подоконникам')
            variant = data.get('variant')
            if variant not in ('1', '2'):
                raise ValueError('Выберите вариант оформления')
            template = (self.server.private / entry['variants'][variant]).resolve()
            if not template.is_relative_to(self.server.private):
                raise ValueError('Шаблон недоступен')
            result = build_archive(template, data, [self.server.assets[key] for key in ids], passport_pending=passport_pending)
            self.send(200, result, 'application/zip')
        except ContractError as exc:
            self.send(exc.status, {'error': str(exc), 'code': exc.code or 'customer_failed'})
        except (ValueError, KeyError, TypeError):
            self.send(400, {'error': 'Проверьте обязательные поля, даты, оплату и выбранные приложения'})
        except Exception:
            self.send(500, {'error': 'Сборка не завершена. Проверьте локальный шаблон и LibreOffice.'})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--private-dir', type=Path, default=Path('.local-contracts'))
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--origin', default='http://127.0.0.1:3020')
    parser.add_argument('--read-config', type=Path, help='Private configuration of the existing read-only connection')
    args = parser.parse_args()
    live = None
    if args.read_config:
        from .live import configure
        live = configure(args.read_config)
    server = LocalServer(('127.0.0.1', args.port), args.private_dir, args.origin, live=live)
    print(f'Local contract worker: 127.0.0.1:{args.port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
