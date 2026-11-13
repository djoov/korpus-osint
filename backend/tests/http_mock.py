"""Route table for httpx2.MockTransport: tests never touch the real internet."""

from collections.abc import Callable
from typing import Any

import httpx2

from app.ingestion.fetcher import FetchLimits, SafeFetcher

Route = httpx2.Response | Callable[[httpx2.Request], httpx2.Response]

ARTICLE_HTML = """<!doctype html>
<html lang="id"><head>
<meta charset="utf-8">
<title>Anggaran banjir 2025 dipertanyakan | Kabar Contoh</title>
<meta name="author" content="Rina Wartawan">
<meta property="og:site_name" content="Kabar Contoh">
<meta property="article:published_time" content="2026-11-09T08:00:00+07:00">
</head><body>
<nav><a href="/">Beranda</a> <a href="/politik">Politik</a> <a href="/ekonomi">Ekonomi</a></nav>
<article>
<h1>Anggaran banjir 2025 dipertanyakan</h1>
<p>Dana penanggulangan banjir tahun 2025 menjadi sorotan setelah laporan audit menemukan
selisih antara anggaran yang disetujui dan realisasi di lapangan. Selisih tersebut
tercatat di tiga kecamatan yang paling terdampak.</p>
<p>Pemerintah daerah menyatakan akan memberikan klarifikasi tertulis pekan depan.
Warga di daerah terdampak meminta agar daftar penerima bantuan dibuka untuk publik
sehingga penyaluran dapat diperiksa bersama.</p>
<script>alert("this must never appear in extracted text")</script>
</article>
<footer>Hak cipta Kabar Contoh. Semua hak dilindungi.</footer>
</body></html>"""


def html(body: str = ARTICLE_HTML, status: int = 200, **headers: str) -> httpx2.Response:
    return httpx2.Response(
        status,
        headers={"content-type": "text/html; charset=utf-8", **headers},
        content=body.encode(),
    )


def redirect(location: str, status: int = 302) -> httpx2.Response:
    return httpx2.Response(status, headers={"location": location})


class Routes:
    """Maps full URLs to responses and records every request."""

    def __init__(self, routes: dict[str, Route] | None = None) -> None:
        self.routes: dict[str, Route] = dict(routes or {})
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        route = self.routes.get(str(request.url))
        if route is None:
            return httpx2.Response(404)
        return route(request) if callable(route) else route

    def __setitem__(self, url: str, route: Route) -> None:
        self.routes[url] = route


def make_fetcher(routes: Routes, **limits: Any) -> SafeFetcher:
    return SafeFetcher(
        FetchLimits(politeness_s=0, **limits),
        transport=httpx2.MockTransport(routes),
        sleep=lambda _s: None,
    )
