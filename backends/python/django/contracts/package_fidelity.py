"""Keep source OOXML parts byte-for-byte except the explicitly edited document parts."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED


def preserve_package_parts(source, target):
    target = Path(target)
    with ZipFile(source) as original, ZipFile(BytesIO(target.read_bytes())) as edited:
        missing = set(original.namelist()) - set(edited.namelist())
        if any(not path.startswith("word/media/") for path in missing):
            raise ValueError("Преобразование потеряло часть исходного Word-пакета")
        allowed = {
            "word/document.xml",
            "word/_rels/document.xml.rels",
            "docProps/core.xml",
            "[Content_Types].xml",
        }
        original_names = set(original.namelist())
        result = BytesIO()
        with ZipFile(result, "w", ZIP_DEFLATED) as output:
            for name in edited.namelist():
                can_change = name in allowed or name.startswith(("word/header", "word/footer"))
                content = (
                    edited.read(name)
                    if can_change or name not in original_names
                    else original.read(name)
                )
                output.writestr(name, content)
    target.write_bytes(result.getvalue())
