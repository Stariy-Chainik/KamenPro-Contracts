"""Synthetic coverage for the loopback read bridge; no network or customer data."""
import json
import base64
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .live import ReadBridge, REMOTE
from . import test_engine
from .test_engine import valid_data

CONFIG = {"ssh_target": "user@test.example", "container": "api", "domain": "test.bitrix24.ru",
          "user_id": 17, "category_id": 13}


class BridgeTests(unittest.TestCase):
    def test_write_method_rejected_before_subprocess(self):
        bridge = ReadBridge(CONFIG)
        with patch('prototype.contracts.live.subprocess.run') as run:
            for method in ('crm.item.update', 'batch', 'placement.bind'):
                with self.assertRaises(ValueError): bridge.call_method(method, {})
            run.assert_not_called()
        self.assertNotIn('crm.item.update', REMOTE)

    def test_fixed_account_strict_ssh_and_sanitized_errors(self):
        bridge = ReadBridge(CONFIG)
        with patch('prototype.contracts.live.subprocess.run', return_value=SimpleNamespace(stdout=json.dumps({
                'ok': True, 'response': {'result': {'items': []}}}))) as run:
            self.assertEqual(bridge.call_method('crm.item.list', {'entityTypeId': 1038}), {'result': {'items': []}})
            self.assertIn('StrictHostKeyChecking=yes', run.call_args.args[0])
            payload = json.loads(run.call_args.kwargs['input'])
            self.assertEqual((payload['domain'], payload['user_id']), ('test.bitrix24.ru', 17))
        with patch('prototype.contracts.live.subprocess.run', side_effect=RuntimeError('SECRET')):
            with self.assertRaisesRegex(ValueError, 'Не удалось прочитать Битрикс') as err:
                bridge.call_method('crm.item.get', {})
            self.assertNotIn('SECRET', str(err.exception))

    def test_config_cannot_inject_shell_or_ssh_options(self):
        for key, value in [('ssh_target', '-oProxyCommand=evil'), ('ssh_target', 'host;echo'),
                           ('container', 'api;echo'), ('user_id', True), ('category_id', -1)]:
            with self.assertRaises(ValueError): ReadBridge({**CONFIG, key: value})

    def test_download_keeps_file_bytes_and_rejects_foreign_hosts(self):
        from backends.python.django.contracts.catalog import ContractError
        bridge = ReadBridge(CONFIG)
        raw = b'original-file-bytes'
        with patch('prototype.contracts.live.subprocess.run', return_value=SimpleNamespace(stdout=json.dumps({
                'ok': True, 'data': base64.b64encode(raw).decode()}))) as run:
            self.assertEqual(bridge.download('https://test.bitrix24.ru/file'), raw)
            self.assertEqual(json.loads(run.call_args.kwargs['input'])['kind'], 'download')
            run.reset_mock()
            for url in ['http://test.bitrix24.ru/file', 'https://evil.example/file', 'https://test.bitrix24.ru:8080/file']:
                with self.assertRaises(ContractError): bridge.download(url)
            run.assert_not_called()

    def test_remote_download_rechecks_redirect_destination(self):
        from io import StringIO
        from contextlib import redirect_stdout
        from urllib.error import HTTPError
        from email.message import Message
        headers = Message()
        headers['Location'] = 'https://evil.example/file'
        payload = json.dumps({'kind': 'download', 'domain': 'test.bitrix24.ru', 'url': 'https://test.bitrix24.ru/file'})
        output = StringIO()
        with patch('sys.stdin', StringIO(payload)), patch('urllib.request.build_opener') as opener, redirect_stdout(output):
            opener.return_value.open.side_effect = HTTPError('https://test.bitrix24.ru/file', 302, '', headers, None)
            with self.assertRaises(SystemExit): exec(compile(REMOTE, '<fixed-read-helper>', 'exec'), {})
            self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertEqual(json.loads(output.getvalue()), {'ok': False})


class LiveServerTests(unittest.TestCase):
    setUp = test_engine.HarnessTests.setUp
    tearDown = test_engine.HarnessTests.tearDown

    def post(self, path, body):
        from urllib.request import Request, urlopen
        return urlopen(Request(self.base + '/local-contracts/' + path, data=json.dumps(body).encode(), headers={
            'Origin': 'http://127.0.0.1:3020', 'Authorization': 'Bearer ' + self.server.token()}))

    def test_loading_another_card_is_atomic_and_replaces_assets(self):
        from urllib.error import HTTPError
        self.server.live = SimpleNamespace(domain='test.bitrix24.ru')
        card = {'source_id': 23, 'revision': 'new', 'material': 'Кварц'}
        with patch('backends.python.django.contracts.reader.CardReader') as reader:
            reader.return_value.load.return_value = card, {}
            with self.post('load', {'id': 23}) as response: self.assertEqual(response.status, 200)
            self.assertEqual(self.server.config['fields']['source_id'], 23)
            folder = self.server.live_files.name
            reader.return_value.load.side_effect = RuntimeError('SECRET')
            with self.assertRaises(HTTPError) as err: self.post('load', {'id': 24})
            self.assertEqual(err.exception.code, 400)
            self.assertNotIn(b'SECRET', err.exception.read())
            self.assertEqual(self.server.config['fields']['source_id'], 23)
            self.assertTrue(Path(folder).is_dir())

    def test_customer_response_is_not_persisted_in_local_config(self):
        from urllib.error import HTTPError
        self.server.live = SimpleNamespace()
        self.server.config['fields'] = {'source_id': 23, 'revision': 'current'}
        result = {'passport': 'TEST-ID-DATA', 'contact_id': 17}
        with patch('backends.python.django.contracts.reader.CardReader'), patch('backends.python.django.contracts.customer.load', return_value=result):
            with self.post('customer', {'revision': 'current', 'contact_id': 17}) as response:
                self.assertEqual(json.load(response), result)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertNotIn('TEST-ID-DATA', json.dumps(self.server.config))
            with self.assertRaises(HTTPError) as err:
                self.post('customer', {'revision': 'old', 'contact_id': 17})
            self.assertEqual(err.exception.code, 409)

    def test_new_card_replaces_previous_attachments_and_keeps_original_bytes(self):
        from io import BytesIO
        from PIL import Image
        image = BytesIO()
        Image.new('RGB', (10, 10), 'white').save(image, format='PNG')
        raw = image.getvalue()
        self.server.live = SimpleNamespace(domain='test.bitrix24.ru')
        self.server.assets['old'] = Path(self.tmp.name) / 'previous.png'
        self.server.executive_ids.add('old')
        card = {'source_id': 23, 'revision': 'new'}
        assets = {'a': {'name': 'file', 'role': 'executive', 'url': 'https://test.bitrix24.ru/file?auth=SECRET'}}
        with patch('backends.python.django.contracts.reader.CardReader') as reader, patch(
                'backends.python.django.contracts.files.download', return_value=raw):
            reader.return_value.load.return_value = card, assets
            with self.post('load', {'id': 23}): pass
        self.assertNotIn('old', self.server.assets)
        self.assertEqual(len(self.server.executive_ids), 1)
        key = next(iter(self.server.executive_ids))
        self.assertEqual(self.server.assets[key].read_bytes(), raw)
        self.assertNotIn('SECRET', json.dumps(self.server.config))

    def test_invalid_card_id_does_not_invoke_live_read(self):
        from urllib.error import HTTPError
        self.server.live = SimpleNamespace()
        with patch.object(self.server, 'load_live_card') as load:
            for value in (True, -1, '23', 2147483648):
                with self.assertRaises(HTTPError): self.post('load', {'id': value})
            load.assert_not_called()

    def test_changed_card_blocks_generation(self):
        from urllib.error import HTTPError
        self.server.live = SimpleNamespace()
        self.server.live_files = __import__('tempfile').TemporaryDirectory()
        self.server.config['fields'] = {'source_id': 23, 'revision': 'old'}
        with patch('backends.python.django.contracts.reader.CardReader') as reader, patch('prototype.contracts.server.build_archive') as build:
            reader.return_value.load.return_value = {'revision': 'changed'}, {}
            with self.assertRaises(HTTPError) as err:
                self.post('generate', {**valid_data(), 'revision': 'old'})
            self.assertEqual(err.exception.code, 409)
            build.assert_not_called()
