import pytest

from app.ingestion.urls import UrlNotAllowed, canonicalize, host_of, is_public_ip, validate_url


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.8.9.10",
        "0.0.0.0",  # noqa: S104
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "100.64.0.1",  # carrier-grade NAT
        "169.254.169.254",  # cloud metadata
        "224.0.0.1",  # multicast (Python's is_global says True)
        "255.255.255.255",
        "192.0.2.1",  # documentation
        "198.18.0.1",  # benchmarking
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "ff02::1",
        "::ffff:127.0.0.1",  # IPv4-mapped
        "::ffff:10.0.0.1",
        "::127.0.0.1",  # IPv4-compatible (Python's is_global says True)
        "64:ff9b::a00:1",  # NAT64 of 10.0.0.1 (Python's is_global says True)
        "2002:7f00:1::",  # 6to4 of 127.0.0.1
    ],
)
def test_non_public_addresses_are_blocked(address: str) -> None:
    assert is_public_ip(address) is False


@pytest.mark.parametrize(
    "address", ["8.8.8.8", "1.1.1.1", "2606:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"]
)
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_public_ip(address) is True


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://example.org/file", "scheme"),
        ("file:///etc/passwd", "scheme"),
        ("javascript:alert(1)", "scheme"),
        ("gopher://example.org", "scheme"),
        ("example.org/no-scheme", "scheme"),
        ("https://user:pass@example.org/", "credentials"),
        ("https://user@example.org/", "credentials"),
        ("https://example.org:8080/", "port"),
        ("http://example.org:22/", "port"),
        ("https://example.org:99999/", "host"),
        ("https:///path-only", "host"),
        ("http://localhost/", "host"),
        ("http://LOCALHOST./admin", "host"),
        ("http://printer.local/", "host"),
        ("http://db.internal/", "host"),
        ("http://intranet/", "host"),
        ("http://127.0.0.1/", "host"),
        ("http://[::1]/", "host"),
        ("http://169.254.169.254/latest/meta-data/", "host"),
        ("http://[::ffff:127.0.0.1]/", "host"),
        ("https://example.org/" + "a" * 2100, "length"),
    ],
)
def test_rejected_urls_report_a_reason(url: str, reason: str) -> None:
    with pytest.raises(UrlNotAllowed) as caught:
        validate_url(url)

    assert caught.value.reason == reason
    assert caught.value.status_code == 422
    assert caught.value.details == {"reason": reason}


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/",
        "http://example.org:80/a",
        "https://example.org:443/a",
        "  https://news.example.co.id/berita?id=1  ",
        "https://8.8.8.8/",
        "https://bücher.example/",
    ],
)
def test_accepted_urls(url: str) -> None:
    validate_url(url)


@pytest.mark.parametrize(
    ("url", "canonical"),
    [
        ("HTTPS://Example.ORG", "https://example.org/"),
        ("https://example.org:443/a#section", "https://example.org/a"),
        ("http://example.org:80/a", "http://example.org/a"),
        (
            "https://example.org/a?utm_source=x&id=7&fbclid=y&UTM_Medium=z&b=",
            "https://example.org/a?id=7&b=",
        ),
        ("https://example.org/a?z=1&a=2", "https://example.org/a?z=1&a=2"),  # order kept
        ("https://bücher.example/", "https://xn--bcher-kva.example/"),
        ("https://example.org/Path/Case", "https://example.org/Path/Case"),  # path kept
    ],
)
def test_canonicalization(url: str, canonical: str) -> None:
    assert canonicalize(url) == canonical


def test_host_of_strips_path_query_and_case() -> None:
    assert host_of("https://News.Example.org/a?token=secret") == "news.example.org"
