import os
from urllib.request import Request, urlopen

host = os.environ.get("DEALWATCH_ALLOWED_HOSTS", "").split(",")[0].strip() or "localhost"
request = Request("http://127.0.0.1:8000/healthz/", headers={"Host": host})
with urlopen(request, timeout=2) as response:
    if response.status != 200 or response.read(256) != b'{"status": "ok"}':
        raise SystemExit(1)
