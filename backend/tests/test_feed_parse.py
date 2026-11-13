"""RSS/Atom parsing (no database, no network)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.feeds.parse import FeedEntry, FeedParseError, newest, parse_date, parse_feed

BASE = "https://kabar.example.org/feed.xml"

RSS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel>
  <title>Kabar Contoh - Nasional</title>
  <link>https://kabar.example.org/</link>
  <description>Berita</description>
  <item>
    <title>Anggaran banjir &amp;lt;b&amp;gt;dipertanyakan&amp;lt;/b&amp;gt;</title>
    <link>https://kabar.example.org/berita/1</link>
    <pubDate>Mon, 09 Nov 2026 08:00:00 +0700</pubDate>
    <dc:creator>Rina Wartawan</dc:creator>
    <description>Ringkasan yang tidak disimpan</description>
  </item>
  <item>
    <title>Tanpa link, guid permalink</title>
    <guid>https://kabar.example.org/berita/2</guid>
    <author>redaksi@kabar.example.org (Tim Redaksi)</author>
  </item>
  <item>
    <title>Relative link</title>
    <link>/berita/3</link>
    <author>redaksi@kabar.example.org</author>
  </item>
  <item>
    <title>guid that is not a link</title>
    <guid isPermaLink="false">tag:kabar,2026:4</guid>
  </item>
  <item>
    <title>Script link</title>
    <link>javascript:alert(1)</link>
  </item>
</channel>
</rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://blog.example.net/">
  <title type="html">Catatan &lt;i&gt;Audit&lt;/i&gt;</title>
  <link rel="self" href="https://blog.example.net/atom.xml"/>
  <link href="https://blog.example.net/"/>
  <id>urn:uuid:1</id>
  <updated>2026-11-10T10:00:00Z</updated>
  <entry>
    <title>Temuan kedua</title>
    <link rel="alternate" type="text/html" href="posts/2"/>
    <link rel="enclosure" href="https://blog.example.net/files/2.mp3"/>
    <id>urn:uuid:2</id>
    <published>2026-11-10T09:00:00+07:00</published>
    <updated>2026-11-10T10:00:00Z</updated>
    <author><name>Dewi</name><email>dewi@example.net</email></author>
  </entry>
  <entry>
    <title type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"
      >Temuan <b>pertama</b></div></title>
    <link href="https://blog.example.net/posts/1"/>
    <id>urn:uuid:3</id>
    <updated>2026-11-01T00:00:00Z</updated>
  </entry>
</feed>"""

RDF = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel rdf:about="https://lama.example.org/">
    <title>Portal Lama</title>
    <link>https://lama.example.org/</link>
  </channel>
  <item rdf:about="https://lama.example.org/a">
    <title>Artikel A</title>
    <link>https://lama.example.org/a</link>
    <dc:date>2026-10-01T12:00:00+07:00</dc:date>
    <dc:creator>Budi</dc:creator>
  </item>
  <item rdf:about="https://lama.example.org/b">
    <title>Artikel B</title>
  </item>
</rdf:RDF>"""


def test_rss_channel_and_entries() -> None:
    feed = parse_feed(RSS, BASE)

    assert feed.format == "rss"
    assert feed.title == "Kabar Contoh - Nasional"
    assert feed.site_url == "https://kabar.example.org/"
    first, second, third, fourth, fifth = feed.entries
    assert first.link == "https://kabar.example.org/berita/1"
    assert first.title == "Anggaran banjir dipertanyakan"  # escaped HTML becomes text
    assert first.author == "Rina Wartawan"
    assert first.published_at_raw == "Mon, 09 Nov 2026 08:00:00 +0700"
    assert first.published_at == datetime(2026, 11, 9, 1, 0, tzinfo=UTC)
    assert second.link == "https://kabar.example.org/berita/2"  # guid as permalink
    assert second.author == "Tim Redaksi"  # the name, not the address
    assert third.link == "https://kabar.example.org/berita/3"  # resolved against the feed
    assert third.author is None  # a bare e-mail address is not kept
    assert fourth.link is None  # isPermaLink="false"
    assert fifth.link is None  # only http(s)


def test_atom_feed_and_entries() -> None:
    feed = parse_feed(ATOM, BASE)

    assert feed.format == "atom"
    assert feed.title == "Catatan Audit"
    assert feed.site_url == "https://blog.example.net/"
    second, first = feed.entries
    assert second.link == "https://blog.example.net/posts/2"  # xml:base, alternate link
    assert second.author == "Dewi"
    assert second.published_at == datetime(2026, 11, 10, 2, 0, tzinfo=UTC)
    assert second.published_at_raw == "2026-11-10T09:00:00+07:00"
    assert first.title == "Temuan pertama"
    # `updated` orders entries but is not a publication date.
    assert first.published_at is None
    assert first.published_at_raw is None
    assert first.sort_date == datetime(2026, 11, 1, tzinfo=UTC)


def test_rss_1_0_rdf() -> None:
    feed = parse_feed(RDF, BASE)

    assert (feed.format, feed.title, feed.site_url) == (
        "rdf",
        "Portal Lama",
        "https://lama.example.org/",
    )
    a, b = feed.entries
    assert (a.link, a.author, a.published_at_raw) == (
        "https://lama.example.org/a",
        "Budi",
        "2026-10-01T12:00:00+07:00",
    )
    assert b.link == "https://lama.example.org/b"  # from rdf:about


def test_small_mistakes_are_tolerated() -> None:
    data = b"""<rss version="2.0"><channel><title>A & B</title>
    <item><title>Satu</title><link>https://x.example.org/1</link></item>
    </channel></rss>"""

    feed = parse_feed(data, BASE)

    assert [e.link for e in feed.entries] == ["https://x.example.org/1"]


def test_external_entities_are_not_resolved(tmp_path) -> None:  # noqa: ANN001
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    data = f"""<?xml version="1.0"?>
<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///{secret.as_posix()}">]>
<rss version="2.0"><channel><title>&xxe;</title>
<item><title>&xxe;</title><link>https://x.example.org/1</link></item>
</channel></rss>""".encode()

    feed = parse_feed(data, BASE)

    assert "TOP-SECRET" not in (feed.title or "")
    assert all("TOP-SECRET" not in (e.title or "") for e in feed.entries)


def test_entity_expansion_bomb_is_not_expanded() -> None:
    entities = ['<!ENTITY l0 "lol">'] + [
        f'<!ENTITY l{i} "{f"&l{i - 1};" * 10}">' for i in range(1, 10)
    ]
    lol = "".join(entities)
    data = f"""<?xml version="1.0"?><!DOCTYPE rss [{lol}]>
<rss version="2.0"><channel><title>&l9;</title></channel></rss>""".encode()

    feed = parse_feed(data, BASE)  # returns quickly instead of expanding 10^9 strings

    assert len(feed.title or "") < 1000


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "empty"),
        (b"   \n", "empty"),
        (b"not xml at all", "not readable XML"),
        (b"<!doctype html><html><body>Hi</body></html>", "web page"),
        (b"<?xml version='1.0'?><html><head/></html>", "web page"),
        (b"<?xml version='1.0'?><note><to>x</to></note>", "not an RSS or Atom"),
        (b"<rss version='2.0'><nochannel/></rss>", "no channel"),
        (b"<feed><entry/></feed>", "not an RSS or Atom"),  # no Atom namespace
    ],
)
def test_documents_that_are_not_feeds(data: bytes, message: str) -> None:
    with pytest.raises(FeedParseError, match=message):
        parse_feed(data, BASE)


def test_feed_with_no_items_is_valid() -> None:
    feed = parse_feed(b"<rss version='2.0'><channel><title>Sepi</title></channel></rss>", BASE)

    assert (feed.title, feed.entries) == ("Sepi", [])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Mon, 09 Nov 2026 08:00:00 +0700", datetime(2026, 11, 9, 1, tzinfo=UTC)),
        ("Mon, 09 Nov 2026 08:00:00 GMT", datetime(2026, 11, 9, 8, tzinfo=UTC)),
        ("2026-11-09T08:00:00Z", datetime(2026, 11, 9, 8, tzinfo=UTC)),
        ("2026-11-09", datetime(2026, 11, 9, tzinfo=UTC)),  # no zone: taken as UTC
        ("2026-11-09T08:00:00", datetime(2026, 11, 9, 8, tzinfo=UTC)),
        ("kemarin sore", None),
        ("", None),
        (None, None),
        ("Mon, 09 Nov 1066 08:00:00 GMT", None),  # implausible
    ],
)
def test_parse_date(raw: str | None, expected: datetime | None) -> None:
    parsed = parse_date(raw)
    assert parsed == expected
    if parsed is not None:
        assert parsed.tzinfo is not None


def test_parse_date_keeps_the_offset() -> None:
    parsed = parse_date("2026-11-09T08:00:00+07:00")

    assert parsed is not None
    assert parsed.utcoffset() == timezone(timedelta(hours=7)).utcoffset(None)


def _entry(link: str | None, day: int | None) -> FeedEntry:
    date = datetime(2026, 11, day, tzinfo=UTC) if day else None
    return FeedEntry(link, link, None, date, None, date)


def test_newest_sorts_by_date_when_every_entry_has_one() -> None:
    entries = [_entry("a", 1), _entry("b", 9), _entry(None, 10), _entry("c", 5)]

    assert [e.link for e in newest(entries, 2)] == ["b", "c"]


def test_newest_keeps_feed_order_when_dates_are_missing() -> None:
    entries = [_entry("a", 1), _entry("b", None), _entry("c", 5)]

    assert [e.link for e in newest(entries, 2)] == ["a", "b"]


def test_long_values_are_capped() -> None:
    title = "x" * 5000
    data = f"<rss version='2.0'><channel><title>{title}</title></channel></rss>".encode()

    assert len(parse_feed(data, BASE).title or "") == 1000
