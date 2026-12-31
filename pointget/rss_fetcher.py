import hashlib
import html
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from pointget.normalizer import contains_site_keyword, normalize_site_name

USER_AGENT = "PeyPeak-RSS-Collector/1.0"

ATOM_NS = "http://www.w3.org/2005/Atom"
RSS1_NS = "http://purl.org/rss/1.0/"
CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"
DC_NS = "http://purl.org/dc/elements/1.1/"

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"\s+")
_XML_INVALID_CHARS_RE = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_POINT_AMOUNT_RE = re.compile(
    r"\d[\d,\.]*\s*(?:pt|pts|p|ポイント|円|万円)",
    re.IGNORECASE,
)


@dataclass
class FeedEntry:
    entry_id: str
    feed_name: str
    title: str
    link: str
    summary: str
    published_at: datetime | None
    default_site: str | None = None


def strip_html(text: str, max_length: int = 2500) -> str:
    """HTMLタグ・script/styleブロックを除去し、テキストを整形して長さ制限する。"""
    if not text:
        return ""
    cleaned = _SCRIPT_STYLE_RE.sub(" ", text)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
    return cleaned


def parse_datetime(raw: str | None) -> datetime | None:
    """RFC 2822 または ISO 8601 の日時文字列を UTC datetime に変換する。"""
    if not raw or not raw.strip():
        return None
    value = raw.strip()

    # RFC 2822 (RSS 2.0 pubDate など)
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        pass

    # ISO 8601 (Atom updated/published, RSS 1.0 dc:date など)
    try:
        iso_value = value[:-1] + "+00:00" if value.endswith("Z") else value
        dt = datetime.fromisoformat(iso_value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _child_text(element: ET.Element, *tags: str) -> str:
    for tag in tags:
        node = element.find(tag)
        if node is not None and node.text and node.text.strip():
            return node.text.strip()
    return ""


def _build_entry_id(
    feed_name: str,
    raw_id: str,
    link: str,
    title: str,
    raw_published: str,
) -> str:
    if raw_id:
        return raw_id
    if link:
        return link
    digest = hashlib.sha256(
        f"{feed_name}|{title}|{raw_published}".encode("utf-8")
    ).hexdigest()
    return f"sha256:{digest}"


def parse_feed_xml(
    xml_bytes: bytes,
    feed_name: str,
    default_site: str | None = None,
) -> list[FeedEntry]:
    """RSS 2.0 / Atom 1.0 / RSS 1.0 (RDF) のXMLを FeedEntry リストへ変換する。"""
    cleaned_bytes = xml_bytes.lstrip(b"\xef\xbb\xbf")
    cleaned_bytes = _XML_INVALID_CHARS_RE.sub(b"", cleaned_bytes)
    root = ET.fromstring(cleaned_bytes)

    norm_default_site = normalize_site_name(default_site) if default_site else None
    entries: list[FeedEntry] = []

    # RSS 2.0 (<rss><channel><item>)
    rss2_items = root.findall("./channel/item")
    if rss2_items:
        for item in rss2_items:
            title = strip_html(_child_text(item, "title"), max_length=300)
            link = _child_text(item, "link")
            raw_id = _child_text(item, "guid")
            description = _child_text(item, "description")
            content_encoded = _child_text(item, f"{{{CONTENT_NS}}}encoded")
            summary_parts = [strip_html(p) for p in (description, content_encoded) if p]
            summary = strip_html(" ".join(summary_parts))
            raw_pub = _child_text(item, "pubDate", f"{{{DC_NS}}}date")
            published_at = parse_datetime(raw_pub)
            entry_id = _build_entry_id(feed_name, raw_id, link, title, raw_pub)

            entries.append(
                FeedEntry(
                    entry_id=entry_id,
                    feed_name=feed_name,
                    title=title,
                    link=link,
                    summary=summary,
                    published_at=published_at,
                    default_site=norm_default_site,
                )
            )
        return entries

    # Atom 1.0 (<feed xmlns="http://www.w3.org/2005/Atom"><entry>)
    atom_entries = root.findall(f"{{{ATOM_NS}}}entry")
    if atom_entries:
        for item in atom_entries:
            title = strip_html(_child_text(item, f"{{{ATOM_NS}}}title"), max_length=300)
            raw_id = _child_text(item, f"{{{ATOM_NS}}}id")

            link = ""
            fallback_link = ""
            for link_el in item.findall(f"{{{ATOM_NS}}}link"):
                href = (link_el.attrib.get("href") or "").strip()
                if not href:
                    continue
                rel = (link_el.attrib.get("rel") or "alternate").strip().lower()
                if rel == "alternate":
                    link = href
                    break
                if not fallback_link:
                    fallback_link = href
            if not link:
                link = fallback_link

            summary_raw = _child_text(item, f"{{{ATOM_NS}}}summary")
            content_raw = _child_text(item, f"{{{ATOM_NS}}}content")
            summary_parts = [strip_html(p) for p in (summary_raw, content_raw) if p]
            summary = strip_html(" ".join(summary_parts))
            raw_pub = _child_text(
                item,
                f"{{{ATOM_NS}}}published",
                f"{{{ATOM_NS}}}updated",
            )
            published_at = parse_datetime(raw_pub)
            entry_id = _build_entry_id(feed_name, raw_id, link, title, raw_pub)

            entries.append(
                FeedEntry(
                    entry_id=entry_id,
                    feed_name=feed_name,
                    title=title,
                    link=link,
                    summary=summary,
                    published_at=published_at,
                    default_site=norm_default_site,
                )
            )
        return entries

    # RSS 1.0 / RDF (<rdf:RDF><item xmlns="http://purl.org/rss/1.0/">)
    rdf_items = root.findall(f"{{{RSS1_NS}}}item")
    if rdf_items:
        for item in rdf_items:
            title = strip_html(_child_text(item, f"{{{RSS1_NS}}}title"), max_length=300)
            link = _child_text(item, f"{{{RSS1_NS}}}link")
            raw_id = (
                item.attrib.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about") or ""
            ).strip()
            description = _child_text(item, f"{{{RSS1_NS}}}description")
            content_encoded = _child_text(item, f"{{{CONTENT_NS}}}encoded")
            summary_parts = [strip_html(p) for p in (description, content_encoded) if p]
            summary = strip_html(" ".join(summary_parts))
            raw_pub = _child_text(item, f"{{{DC_NS}}}date")
            published_at = parse_datetime(raw_pub)
            entry_id = _build_entry_id(feed_name, raw_id, link, title, raw_pub)

            entries.append(
                FeedEntry(
                    entry_id=entry_id,
                    feed_name=feed_name,
                    title=title,
                    link=link,
                    summary=summary,
                    published_at=published_at,
                    default_site=norm_default_site,
                )
            )
        return entries

    return entries


def fetch_feed(
    feed_config: dict[str, Any],
    timeout: int = 15,
    max_items: int = 15,
    max_age_days: int = 14,
    session: Any = None,
    now_utc: datetime | None = None,
) -> list[FeedEntry]:
    """指定フィードを取得・パースし、公開日フィルタと件数制限を適用して返す。"""
    name = str(feed_config.get("name") or feed_config.get("url") or "unknown")
    url = str(feed_config.get("url") or "").strip()
    default_site = feed_config.get("default_site")

    if not url:
        print(f"⚠️ フィードURLが空のためスキップ: {name}")
        return []

    http = session if session is not None else requests
    headers = {"User-Agent": USER_AGENT}

    try:
        response = http.get(url, headers=headers, timeout=timeout)
    except Exception as e:
        print(f"⚠️ フィード取得失敗 ({name}): {e}")
        return []

    if response.status_code != 200:
        print(f"⚠️ フィードHTTPエラー ({name}): status={response.status_code}")
        return []

    try:
        entries = parse_feed_xml(response.content, feed_name=name, default_site=default_site)
    except ET.ParseError as e:
        print(f"⚠️ フィードXML解析エラー ({name}): {e}")
        return []

    cutoff = None
    if max_age_days and max_age_days > 0:
        base_now = now_utc or datetime.now(timezone.utc)
        cutoff = base_now - timedelta(days=max_age_days)

    filtered: list[FeedEntry] = []
    for entry in entries:
        if cutoff is not None and entry.published_at is not None and entry.published_at < cutoff:
            continue
        filtered.append(entry)
        if max_items and len(filtered) >= max_items:
            break

    return filtered


def is_relevant_entry(entry: FeedEntry) -> bool:
    """
    Gemini呼び出し前の事前フィルタ:
    1. default_site が指定されているか、本文にポイントサイト名/別名/「ポイントサイト」を含む
    2. かつポイント数または金額の数値表現（例: 10,000pt, 5000円, 1.5万円）を含む
    """
    text = unicodedata.normalize("NFKC", f"{entry.title} {entry.summary}")
    has_site = entry.default_site is not None or contains_site_keyword(text)
    if not has_site:
        return False
    return bool(_POINT_AMOUNT_RE.search(text))
