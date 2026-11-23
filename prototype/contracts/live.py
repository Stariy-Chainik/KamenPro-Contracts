"""Optional development-only read bridge; OAuth credentials stay on the existing server."""

import base64
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


REMOTE = '''import os, json, sys, logging
p = json.loads(sys.stdin.read())
if p.get("kind") == "download":
    import base64
    from urllib.parse import urlsplit, urljoin
    from urllib.request import build_opener, HTTPRedirectHandler, Request
    from urllib.error import HTTPError
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs): return None
    try:
        url = p["url"]
        opener = build_opener(NoRedirect())
        for attempt in range(4):
            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.hostname not in {p["domain"], "cdn-ru.bitrix24.ru"}:
                raise ValueError()
            if parsed.username or parsed.password or parsed.port not in (None, 443):
                raise ValueError()
            try:
                response = opener.open(Request(url, headers={"Accept": "image/*,application/pdf"}), timeout=30)
            except HTTPError as exc:
                if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                    url = urljoin(url, exc.headers["Location"])
                    continue
                raise
            with response: raw = response.read(10000001)
            if len(raw) > 10000000: raise ValueError()
            print(json.dumps({"ok": True, "data": base64.b64encode(raw).decode()}))
            break
        else: raise ValueError()
    except Exception:
        print(json.dumps({"ok": False}))
    sys.exit()
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")
import django
django.setup()
from bitrix_auth.models import Bitrix24Account
from b24pysdk import Config
Config().configure(log_level=logging.CRITICAL)
if p["method"] not in {"crm.item.get", "crm.item.list", "crm.item.fields", "crm.status.list", "crm.contact.get", "crm.contact.list", "crm.requisite.list", "crm.address.list"}:
    raise ValueError("Write methods are forbidden")
try:
    account = Bitrix24Account.objects.get(domain=p["domain"], b24_user_id=p["user_id"], status="active")
    result = account.call_method(p["method"], p["params"])
    print(json.dumps({"ok": True, "response": result}, ensure_ascii=False))
except Exception:
    print(json.dumps({"ok": False}))
'''


class ReadBridge:
    def __init__(self, config):
        # All values are local administrator configuration, never request parameters.
        self.target = config["ssh_target"]
        container = config["container"]
        self.domain = config["domain"]
        self.b24_user_id = config["user_id"]
        self.category_id = config["category_id"]
        if (not re.fullmatch(r"[A-Za-z0-9_.@-]{1,200}", self.target)
                or self.target.startswith("-")
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", container)
                or not re.fullmatch(r"[a-z0-9.-]+\.bitrix24\.[a-z]{2,}", self.domain)
                or type(self.b24_user_id) is not int or self.b24_user_id < 1
                or type(self.category_id) is not int or self.category_id < 0):
            raise ValueError("Invalid private read configuration")
        self.member_id = "local-read:" + self.domain
        self.command = "docker exec -i " + shlex.quote(container) + " python -c " + shlex.quote(REMOTE)

    def call_method(self, method, params):
        from backends.python.django.contracts.reader import READ_METHODS
        if method not in READ_METHODS:
            raise ValueError("Write methods are forbidden")
        payload = {"method": method, "params": params, "domain": self.domain, "user_id": self.b24_user_id}
        return self._execute(payload)["response"]

    def download(self, url):
        from backends.python.django.contracts.files import approved_url, MAX_FILE_BYTES
        url = approved_url(url, self.domain)
        result = self._execute({"kind": "download", "url": url, "domain": self.domain})
        raw = base64.b64decode(result["data"], validate=True)
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError("Приложение слишком большое")
        return raw

    def _execute(self, payload):
        try:
            process = subprocess.run([
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                "-o", "StrictHostKeyChecking=yes", self.target, self.command,
            ], input=json.dumps(payload), text=True, capture_output=True, timeout=65, check=True)
            response = json.loads(process.stdout)
            if not response.get("ok"):
                raise ValueError()
            return response
        except Exception:
            # Never forward subprocess output, SDK exceptions, credentials, or file URLs.
            raise ValueError("Не удалось прочитать Битрикс. Проверьте подключение.") from None


def configure(path):
    # Imported only for explicit local live mode; the offline harness has no Django requirement.
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "backends/python/django"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")
    import django
    django.setup()
    from django.conf import settings
    settings.CONTRACTS_FIELD_MAP = json.loads(
        (root / "backends/python/django/contracts/profiles/kamenpro-fields.json").read_text()
    )
    return ReadBridge(json.loads(path.read_text()))
