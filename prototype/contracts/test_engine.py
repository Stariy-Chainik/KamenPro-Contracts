from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from docx import Document
from PIL import Image
from .engine import build_docx, payments, payment_from_fields, validate
from .server import LocalServer


def valid_data():
    return dict(number='ТЕСТ-1', date='2026-11-15', customer='Тестовый Заказчик',
                phone='+7 000 000-00-00', email='', address='Тестовый адрес',
                passport='ТЕСТ 000000', issued_by='Тестовый орган', issued_date='2020-01-01',
                registration='Тестовый адрес регистрации', variant='1', amount='71500.01',
                scheme='50/20/30', method='online', min_days=12, max_days=19,
                attachments_confirmed=True, template_confirmed=True,
                template='preliminary-acrylic', product='other')


class EngineTests(unittest.TestCase):
    def test_payment_rounding_keeps_total_exact(self):
        for scheme in ('70/30', '80/20', '50/20/30', '100'):
            self.assertEqual(sum(payments('71500.01', scheme)), Decimal('71500.01'))
        self.assertEqual(payments('71500', '50/20/30'), (Decimal('35750'), Decimal('14300'), Decimal('21450')))
        for bad in ('NaN', 'Infinity', '-1', '0', 'nope'):
            with self.assertRaises(ValueError):
                payments(bad, '70/30')

    def test_title_never_controls_payment(self):
        self.assertEqual(payment_from_fields({'title': '50%', 'payment_terms': '70/30 (30 – при доставке)'}), '70/30')
        self.assertEqual(payment_from_fields({'title': '50/20/30'}), '')
        self.assertEqual(payment_from_fields({'payment_terms': '70/300'}), '')

    def test_require_explicit_template_and_order_confirmation(self):
        for flag in ('template_confirmed', 'attachments_confirmed'):
            data = valid_data()
            data[flag] = False
            with self.assertRaises(ValueError):
                validate(data)
        data = valid_data()
        data['date'] = ''
        with self.assertRaises(ValueError):
            validate(data)

    def test_images_keep_original_bytes_and_manager_order(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            template = root / 'template.docx'
            doc = Document()
            doc.add_paragraph('Договор {{number}} {{customer}}')
            doc.add_paragraph('{{payment_first}}')
            doc.add_paragraph('{{ATTACHMENTS}}')
            doc.add_paragraph('Сохранённая инструкция по уходу')
            doc.save(template)
            images = []
            for i, color in enumerate(('red', 'blue')):
                path = root / f'{i}.png'
                Image.new('RGB', (100, 200), color).save(path)
                images.append(path)
            output = root / 'result.docx'
            build_docx(template, valid_data(), list(reversed(images)), output)
            result = Document(output)
            text = '\n'.join(p.text for p in result.paragraphs)
            self.assertIn('Тестовый Заказчик', text)
            self.assertNotIn('{{', text)
            self.assertIn('инструкция по уходу', text)
            ids = result.element.xpath('.//a:blip/@r:embed')
            actual = [hashlib.sha256(result.part.related_parts[rid].blob).hexdigest() for rid in ids]
            self.assertEqual(actual, [hashlib.sha256(path.read_bytes()).hexdigest() for path in reversed(images)])
            with ZipFile(output) as archive:
                self.assertIsNone(archive.testzip())


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / 'card.json').write_text(json.dumps({'fields': {}, 'attachments': []}))
        Document().save(root / 'variant-1.docx')
        self.server = LocalServer(('127.0.0.1', 0), root, 'http://127.0.0.1:3020')
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def test_private_card_requires_token_and_session_requires_local_origin(self):
        with self.assertRaises(HTTPError) as err:
            urlopen(self.base + '/local-contracts/card')
        self.assertEqual(err.exception.code, 401)
        request = Request(self.base + '/local-contracts/session', data=b'{}', headers={'Origin': 'https://example.org'})
        with self.assertRaises(HTTPError) as err:
            urlopen(request)
        self.assertEqual(err.exception.code, 403)
        token = self.server.token()
        self.assertTrue(self.server.valid_token(token))
        self.assertFalse(self.server.valid_token(token + 'x'))

    def test_generation_without_executive_drawing_is_allowed(self):
        data = valid_data()
        data['attachment_ids'] = ['0']
        self.server.assets['0'] = Path(self.tmp.name) / 'some.png'
        request = Request(self.base + '/local-contracts/generate', data=json.dumps(data).encode(), headers={
            'Origin': 'http://127.0.0.1:3020', 'Authorization': 'Bearer ' + self.server.token()})
        with patch('prototype.contracts.server.build_archive', return_value=b'ZIP') as build:
            with urlopen(request) as response:
                self.assertEqual(response.read(), b'ZIP')
            self.assertEqual(build.call_args.args[2], [self.server.assets['0']])

    def test_saved_card_prefills_date_and_discards_pickup_address_marker(self):
        request = Request(self.base + '/local-contracts/card', headers={'Authorization': 'Bearer ' + self.server.token()})
        for fields, expected in (({}, ('', '')), (
            {'date': '2026-11-17T00:00:00+03:00', 'address': 'самовывоз|;|123'}, ('2026-11-17', '')
        )):
            with self.subTest(fields=fields):
                self.server.config['fields'] = fields
                with urlopen(request) as response:
                    card = json.load(response)
                self.assertEqual(card['date'], expected[0])
                self.assertNotIn('address', card)

    def test_material_recommendations_follow_snapshot_not_stale_code(self):
        self.server.catalog['templates'].append({'id': 'preliminary-quartz', 'variants': {'1': 'test.docx'}})
        for label, code in (('Акриловый камень', 'acrylic'), ('Кварцевый агломерат', 'quartz'), ('Натуральный камень', 'natural'), ('', '')):
            with self.subTest(material=label):
                self.server.config['fields'] = {'material': label, 'material_code': 'acrylic'}
                request = Request(self.base + '/local-contracts/card', headers={'Authorization': 'Bearer ' + self.server.token()})
                with urlopen(request) as response:
                    card = json.load(response)
                self.assertEqual(card['material_code'], code)
                if code in ('acrylic', 'quartz'):
                    self.assertEqual([t['material'] for t in card['templates']], [code])
                self.assertEqual([t['material'] for t in card['templates'] if t['recommended']], [code] if code in ('acrylic', 'quartz') else [])

    def test_generation_filters_by_snapshot_material_even_when_submitted_template_exists(self):
        self.server.config['fields'] = {'material': 'Кварцевый агломерат', 'material_code': 'acrylic'}
        self.server.assets['0'] = Path(self.tmp.name) / 'page.png'
        request = Request(self.base + '/local-contracts/generate', data=json.dumps({
            **valid_data(), 'template': 'preliminary-acrylic', 'attachment_ids': ['0'],
        }).encode(), headers={'Origin': 'http://127.0.0.1:3020', 'Authorization': 'Bearer ' + self.server.token()})
        with patch('prototype.contracts.server.build_archive') as build:
            with self.assertRaises(HTTPError) as err:
                urlopen(request)
            self.assertEqual(err.exception.code, 400)
            build.assert_not_called()

    def test_unknown_template_and_mismatched_scheme_fail_before_build(self):
        self.server.assets['0'] = Path(self.tmp.name) / 'some.png'
        self.server.library['scheme-quartz'] = Path(self.tmp.name) / 'Стяжка Кварц.jpg'
        self.server.assets.update(self.server.library)
        self.server.scheme_ids.add('scheme-quartz')
        for patch_data in (
            {'template': 'pickup-quartz', 'attachment_ids': ['0']},
            {'product': 'window', 'scheme_id': 'scheme-quartz', 'attachment_ids': ['0', 'scheme-quartz']},
        ):
            request = Request(self.base + '/local-contracts/generate', data=json.dumps({**valid_data(), **patch_data}).encode(), headers={
                'Origin': 'http://127.0.0.1:3020', 'Authorization': 'Bearer ' + self.server.token()})
            with self.subTest(patch_data=patch_data), patch('prototype.contracts.server.build_archive') as build:
                with self.assertRaises(HTTPError) as err:
                    urlopen(request)
                self.assertEqual(err.exception.code, 400)
                build.assert_not_called()


if __name__ == '__main__':
    unittest.main()
