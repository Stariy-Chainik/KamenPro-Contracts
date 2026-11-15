"""Prepare private copies only; original templates remain untouched."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from .engine import prepare_template


def write_catalog(root):
    paths = sorted((root / 'schemes').glob('*.jpg'))
    catalog = {'templates': [{'id': 'preliminary-acrylic', 'label': 'Предварительный договор · акрил',
                             'material': 'acrylic', 'max_days': 19,
                             'variants': {'1': 'variant-1.docx', '2': 'variant-2.docx'}}],
               'schemes': [{'id': f'scheme-{index}', 'label': path.name,
                            'file': str(path.relative_to(root)),
                            'material': 'acrylic' if 'Акрил' in path.name else 'quartz'} for index, path in enumerate(paths)]}
    (root / 'catalog.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--templates', type=Path, required=True)
    parser.add_argument('--card', type=Path, required=True, help='Private JSON: fields and attachments')
    parser.add_argument('--assets', type=Path, required=True)
    parser.add_argument('--private-dir', type=Path, default=Path('.local-contracts'))
    args = parser.parse_args()
    if args.private_dir.exists():
        raise SystemExit('Private directory already exists; choose a new directory')
    args.private_dir.mkdir(mode=0o700, parents=True)
    manifest = []
    try:
        for variant, glob in [('1', 'ИВ ПРЕДВАРИТЕЛЬНЫЙ*акрил*.docx'), ('2', '*ВИ ПРЕДВАРИТЕЛЬНЫЙ*акрил*.docx')]:
            paths = list(args.templates.glob(glob))
            if len(paths) != 1:
                raise ValueError('Не найден единственный предварительный шаблон по акрилу')
            source = paths[0]
            prepare_template(source, args.private_dir / f'variant-{variant}.docx')
            manifest.append({'variant': variant, 'source': source.name, 'sha256': hashlib.sha256(source.read_bytes()).hexdigest()})
        (args.private_dir / 'schemes').mkdir()
        for scheme in args.templates.glob('*.jpg'):
            shutil.copyfile(scheme, args.private_dir / 'schemes' / scheme.name)
        card = json.loads(args.card.read_text())
        (args.private_dir / 'assets').mkdir()
        for name in card['attachments']:
            if Path(name).name != name or Path(name).suffix.lower() not in ('.jpg', '.jpeg', '.png'):
                raise ValueError('В прототипе поддерживаются локальные JPG и PNG')
            shutil.copyfile(args.assets / name, args.private_dir / 'assets' / name)
        shutil.copyfile(args.card, args.private_dir / 'card.json')
        write_catalog(args.private_dir)
        (args.private_dir / 'templates.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    except Exception:
        shutil.rmtree(args.private_dir)
        raise
    print('Local private templates and card prepared')


if __name__ == '__main__':
    main()
