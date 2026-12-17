#!/usr/bin/env python3
"""Лёгкий замер производительности PetPulse с сети пользователя.

Запуск:
    python3 scripts/benchmark.py [BASE_URL]

Показывает размеры и время загрузки страницы и её статики (с Accept-Encoding:
gzip), заголовки кеширования, а затем лёгкий нагрузочный тест: 5 параллельных
клиентов, 100 запросов /user/test и 40 запросов /user/.
"""

import concurrent.futures
import gzip
import re
import ssl
import sys
import time
import urllib.request
from urllib.parse import urljoin, urlparse

BASE = (sys.argv[1] if len(sys.argv) > 1 else "https://petpulse-s-gackom.duckdns.org").rstrip("/")
TIMEOUT = 20


def fetch(url: str):
    """GET с Accept-Encoding: gzip. Возвращает (status, headers, body, seconds)."""
    req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=ssl.create_default_context()) as r:
        body = r.read()
        return r.status, r.headers, body, time.perf_counter() - t0


def wire_and_decoded_len(headers, body: bytes):
    """Размер по сети и размер после распаковки (если пришёл gzip)."""
    if headers.get("Content-Encoding", "").lower() == "gzip":
        try:
            return len(body), len(gzip.decompress(body))
        except OSError:
            pass
    return len(body), len(body)


def assets_from_html(html: str):
    urls = re.findall(r'(?:href|src)="([^"]+)"', html)
    # только наш origin и статика/манифест
    return [u for u in urls if u.startswith("/static/")]


def main():
    print(f"=== Замеры: {BASE} ===")
    status, headers, html_body, dt = fetch(BASE + "/user/")
    html = html_body.decode("utf-8", "replace")
    w, d = wire_and_decoded_len(headers, html_body)
    print(f"/user/                      code={status} wire={w:6}B raw={d:6}B enc={headers.get('Content-Encoding', '-'):8} time={dt:.3f}s")

    seen = set()
    total_wire = total_raw = 0
    for path in assets_from_html(html):
        if path in seen:
            continue
        seen.add(path)
        url = urljoin(BASE + "/", path)
        try:
            st, hd, body, dt = fetch(url)
        except Exception as e:  # noqa: BLE001
            print(f"{path:28} ERROR {e}")
            continue
        w, d = wire_and_decoded_len(hd, body)
        total_wire += w
        total_raw += d
        cc = hd.get("Cache-Control", "-")
        print(f"{path:28} code={st} wire={w:6}B raw={d:6}B enc={hd.get('Content-Encoding', '-'):8} cache={cc:34} time={dt:.3f}s")
    if seen:
        print(f"Статика итого:             wire={total_wire}B raw={total_raw}B (сжатие x{total_raw / max(total_wire, 1):.1f})")

    def hit(url):
        t0 = time.perf_counter()
        try:
            st, _hd, _body, _dt = fetch(url)
            return time.perf_counter() - t0, st
        except Exception as e:  # noqa: BLE001
            return time.perf_counter() - t0, f"ERR:{e}"

    print("\n=== Лёгкий нагрузочный тест: 5 параллельных клиентов ===")
    for path, total in [("/user/test", 100), ("/user/", 40)]:
        url = BASE + path
        for _ in range(3):
            hit(url)
        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            results = list(ex.map(hit, [url] * total))
        elapsed = time.perf_counter() - t0
        latencies = sorted(x[0] for x in results)
        errors = [x[1] for x in results if x[1] != 200]
        p50 = latencies[len(latencies) // 2]
        p95 = latencies[int(len(latencies) * 0.95) - 1]
        print(
            f"{path:12} n={total:3} rps={total / elapsed:5.1f} "
            f"p50={p50:.3f}s p95={p95:.3f}s max={latencies[-1]:.3f}s errors={len(errors)}"
        )


if __name__ == "__main__":
    main()
