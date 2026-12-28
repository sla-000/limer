"""LimeTorrents HTML scraper, release parser, and pre-enrichment filter."""

from __future__ import annotations

from dataclasses import dataclass, field
import html
import re
from typing import Optional
import urllib.parse
import urllib.request

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TRACKERS: list[str] = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.qu.ax:6969/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://p4p.arenabg.com:1337/announce",
    "udp://open.free-tracker.ga:6969/announce",
]

_INFOHASH_RE = re.compile(r"/torrent/([0-9A-Fa-f]{40})\.torrent")
_TABLE2_RE = re.compile(r'<table\s+class="table2"[^>]*>(.*?)</table>', re.S | re.I)
_TR_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_A_RE = re.compile(r'<a\s+[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_PAREN_YEAR_RE = re.compile(r"\((19[2-9]\d|20[0-3]\d)\)")
_BARE_YEAR_RE = re.compile(r"(?<!\d)(19[2-9]\d|20[0-3]\d)(?!\d)")
_QUALITY_START_RE = re.compile(
    r"(?:^|[\s._\-\(\[])(2160p|4k|uhd|1080p|720p|480p|web[\s.\-]?dl|web[\s.\-]?rip|"
    r"hd[\s.\-]?rip|blu[\s.\-]?ray|bdrip|brrip|dvd[\s.\-]?scr|dvdrip|hdcam|camrip|cam|"
    r"hdts|telesync|telecine|predvd|remux|repack|hc)(?:$|[\s._\-\)\]])",
    re.I,
)
_TV_EPISODE_RE = re.compile(r"(?:^|[\s._\-\(\[])S\d{1,2}\s*E(?:P)?\d{1,2}(?:$|[\s._\-\)\]])", re.I)
_SIZE_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(TB|GB|MB|KB|B)\b", re.I)
_BRACKET_RE = re.compile(r"\[([^\]]+)\]")

_SIZE_MULTIPLIERS = {
    "B": 1,
    "KB": 1024,
    "MB": 1024**2,
    "GB": 1024**3,
    "TB": 1024**4,
}


@dataclass
class TorrentItem:
    raw_name: str
    display_name: str
    clean_title: str
    year: Optional[int]
    tail_tags: str
    resolution: str
    source: str
    codec: str
    audio_hdr: list[str] = field(default_factory=list)
    quality_summary: str = ""
    quality_rank: int = 0
    size_str: str = ""
    size_bytes: int = 0
    seeders: int = 0
    leechers: int = 0
    added: str = ""
    torrent_url: str = ""
    magnet_url: str = ""
    detail_url: str = ""
    infohash: str = ""


def _strip_tags(text: str) -> str:
    return html.unescape(_TAG_RE.sub("", text)).strip()


def _parse_size_bytes(size_str: str) -> int:
    m = _SIZE_RE.search(size_str.replace(",", ""))
    if not m:
        return 0
    value = float(m.group(1))
    unit = m.group(2).upper()
    return int(value * _SIZE_MULTIPLIERS.get(unit, 1))


def _parse_int(value: str) -> int:
    digits = re.sub(r"[^\d]", "", value)
    return int(digits) if digits else 0


def _decode_title_param(title_param: str) -> str:
    decoded = html.unescape(urllib.parse.unquote_plus(title_param))
    # LimeTorrents encodes spaces as '-' and separators ' - ' as '--'.
    # Protect common hyphenated release tokens before replacing remaining hyphens.
    protected = decoded.replace("--", " \u0000 ")
    token_map = {
        "WEB-DL": "WEB\u0001DL",
        "WEB-Rip": "WEB\u0001Rip",
        "WEB-SCR": "WEB\u0001SCR",
        "Tele-Sync": "Tele\u0001Sync",
        "Pre-DVD": "Pre\u0001DVD",
        "Mis-Adventures": "Mis\u0001Adventures",
        "Sci-Fi": "Sci\u0001Fi",
        "Non-Stop": "Non\u0001Stop",
        "X-Men": "X\u0001Men",
        "Spider-Man": "Spider\u0001Man",
        "Ant-Man": "Ant\u0001Man",
        "5-1": "5.1",
        "7-1": "7.1",
        "2-0": "2.0",
        "H-264": "H.264",
        "H-265": "H.265",
    }
    for src, dst in token_map.items():
        protected = re.sub(re.escape(src), dst, protected, flags=re.I)
    protected = protected.replace("-", " ")
    protected = protected.replace("\u0000", "-")
    protected = protected.replace("\u0001", "-")
    protected = re.sub(r"\s+", " ", protected).strip()
    return protected


def build_magnet_url(infohash: str, display_name: str) -> str:
    if not infohash:
        return ""
    params = [("xt", f"urn:btih:{infohash.upper()}"), ("dn", display_name)]
    for tr in TRACKERS:
        params.append(("tr", tr))
    # Quote safely while preserving ':' in urn:btih:
    parts = [f"xt=urn:btih:{infohash.upper()}"]
    parts.append(f"dn={urllib.parse.quote_plus(display_name)}")
    for tr in TRACKERS:
        parts.append(f"tr={urllib.parse.quote(tr, safe='')}")
    return "magnet:?" + "&".join(parts)


def fetch_limetorrents(url: str, timeout: int = 20) -> list[dict]:
    """Fetch and parse torrent rows from a LimeTorrents listing page."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="ignore")

    return parse_limetorrents_html(body, base_url=url)


def parse_limetorrents_html(body: str, base_url: str = "https://www.limetorrents.fun/") -> list[dict]:
    """Parse raw LimeTorrents HTML into structured row dicts."""
    table_match = _TABLE2_RE.search(body)
    if not table_match:
        raise ValueError("Could not find <table class='table2'> in LimeTorrents HTML")

    rows = _TR_RE.findall(table_match.group(1))
    results: list[dict] = []

    for row_html in rows[1:]:
        tds = _TD_RE.findall(row_html)
        if len(tds) < 5:
            continue

        links = _A_RE.findall(tds[0])
        if len(links) < 2:
            continue

        torrent_url = html.unescape(links[0][0]).strip()
        detail_href = html.unescape(links[1][0]).strip()
        visible_name = _strip_tags(links[1][1])

        detail_url = urllib.parse.urljoin(base_url, detail_href)

        full_name = visible_name
        if visible_name.endswith(".."):
            parsed_tor = urllib.parse.urlparse(torrent_url)
            qs = urllib.parse.parse_qs(parsed_tor.query)
            title_vals = qs.get("title")
            if title_vals and title_vals[0]:
                decoded = _decode_title_param(title_vals[0])
                if len(decoded) >= len(visible_name) - 2:
                    full_name = decoded

        infohash_match = _INFOHASH_RE.search(torrent_url)
        infohash = infohash_match.group(1).upper() if infohash_match else ""

        added = _strip_tags(tds[1])
        size_str = _strip_tags(tds[2])
        seeders = _parse_int(_strip_tags(tds[3]))
        leechers = _parse_int(_strip_tags(tds[4]))

        results.append(
            {
                "raw_name": full_name,
                "visible_name": visible_name,
                "added": added,
                "size_str": size_str,
                "size_bytes": _parse_size_bytes(size_str),
                "seeders": seeders,
                "leechers": leechers,
                "torrent_url": torrent_url,
                "detail_url": detail_url,
                "infohash": infohash,
                "magnet_url": build_magnet_url(infohash, full_name),
            }
        )

    return results


def _clean_title_str(raw: str) -> str:
    cleaned = raw.replace(".", " ").replace("_", " ")
    cleaned = re.sub(r"\s*-\s*$", "", cleaned)
    cleaned = re.sub(r"\s*[\(\[\{]+\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_.,:()[]{}")
    return cleaned


def _extract_quality_details(tail: str) -> dict:
    t = tail
    # Resolution
    resolution = "SD"
    res_score = 10
    if re.search(r"(?:^|[\s._\-\(\[])(2160p|4k|uhd)(?:$|[\s._\-\)\]])", t, re.I):
        resolution = "2160p"
        res_score = 400
    elif re.search(r"(?:^|[\s._\-\(\[])1080p(?:$|[\s._\-\)\]])", t, re.I):
        resolution = "1080p"
        res_score = 300
    elif re.search(r"(?:^|[\s._\-\(\[])720p(?:$|[\s._\-\)\]])", t, re.I):
        resolution = "720p"
        res_score = 200
    elif re.search(r"(?:^|[\s._\-\(\[])480p(?:$|[\s._\-\)\]])", t, re.I):
        resolution = "480p"
        res_score = 100

    # Source
    source = ""
    src_score = 0
    source_patterns = [
        (r"remux", "REMUX", 95),
        (r"blu[\s.\-]?ray|bdrip|brrip", "BluRay", 85),
        (r"web[\s.\-]?dl", "WEB-DL", 70),
        (r"web[\s.\-]?rip", "WEBRip", 55),
        (r"hd[\s.\-]?rip", "HDRip", 40),
        (r"dvd[\s.\-]?rip", "DVDRip", 25),
        (r"dvd[\s.\-]?scr|screener|bdscr|web[\s.\-]?scr", "SCR", 5),
        (r"hdcam|cam[\s.\-]?rip|\bcam\b", "CAM", 2),
        (r"hdts|tele[\s.\-]?sync|\bts\b|hdtc|telecine|\btc\b", "TS", 2),
        (r"pre[\s.\-]?dvd|pdvd", "PreDVD", 2),
    ]
    for pat, label, score in source_patterns:
        if re.search(rf"(?:^|[\s._\-\(\[])(?:{pat})(?:$|[\s._\-\)\]])", t, re.I):
            source = label
            src_score = score
            break

    # Codec
    codec = ""
    codec_score = 0
    if re.search(r"(?:^|[\s._\-\(\[])(x265|hevc|h[\s.\-]?265)(?:$|[\s._\-\)\]])", t, re.I):
        codec = "HEVC/x265"
        codec_score = 15
    elif re.search(r"(?:^|[\s._\-\(\[])av1(?:$|[\s._\-\)\]])", t, re.I):
        codec = "AV1"
        codec_score = 18
    elif re.search(r"(?:^|[\s._\-\(\[])(x264|avc|h[\s.\-]?264)(?:$|[\s._\-\)\]])", t, re.I):
        codec = "x264"
        codec_score = 10

    # Audio / HDR / extra tags
    audio_hdr: list[str] = []
    extra_score = 0
    if re.search(r"(?:^|[\s._\-\(\[])(dv|dovi|dolby[\s.\-]?vision)(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("DV")
        extra_score += 8
    if re.search(r"(?:^|[\s._\-\(\[])hdr10\+?(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("HDR10")
        extra_score += 6
    elif re.search(r"(?:^|[\s._\-\(\[])hdr(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("HDR")
        extra_score += 5
    if re.search(r"(?:^|[\s._\-\(\[])(10[\s.\-]?bits?)(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("10bit")
        extra_score += 4
    if re.search(r"(?:^|[\s._\-\(\[])atmos(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("Atmos")
        extra_score += 4
    if re.search(r"(?:^|[\s._\-\(\[])(ddp?\s*5[\s.]1|dd\+?\s*5[\s.]1|aac\s*5[\s.]1|5[\s.]1)(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("5.1")
        extra_score += 2
    if re.search(r"(?:^|[\s._\-\(\[])(repack|proper)(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("REPACK")
        extra_score += 1
    if re.search(r"(?:^|[\s._\-\(\[])extended(?:\s+cut)?(?:$|[\s._\-\)\]])", t, re.I):
        audio_hdr.append("Extended")

    parts = [p for p in [resolution, source, codec, *audio_hdr] if p]
    summary = " · ".join(parts) if parts else "Unknown"
    return {
        "resolution": resolution,
        "source": source,
        "codec": codec,
        "audio_hdr": audio_hdr,
        "quality_summary": summary,
        "quality_rank": res_score + src_score + codec_score + extra_score,
    }


def parse_release_info(name: str) -> dict:
    """Split a release name into clean movie title, year, tail tags, and quality metadata."""
    normalized = re.sub(r"\s+", " ", html.unescape(name)).strip()
    year: Optional[int] = None
    split_start: Optional[int] = None
    split_end: Optional[int] = None

    # 1. Prefer parenthesized year like "(2026)"
    paren_matches = list(_PAREN_YEAR_RE.finditer(normalized))
    if paren_matches:
        m = paren_matches[-1]
        year = int(m.group(1))
        split_start, split_end = m.start(), m.end()
    else:
        # 2. Otherwise look for a bare year before quality tags (ignore "1917" at index 0 if followed by year later)
        q_match = _QUALITY_START_RE.search(normalized)
        search_limit = q_match.start() + 1 if q_match else len(normalized)
        bare_matches = [
            m for m in _BARE_YEAR_RE.finditer(normalized, 0, min(len(normalized), search_limit + 6))
            if m.start() > 0
        ]
        if bare_matches:
            m = bare_matches[-1]
            year = int(m.group(1))
            split_start, split_end = m.start(), m.end()

    if split_start is not None and split_end is not None:
        raw_title = normalized[:split_start]
        tail = normalized[split_end:].strip()
    else:
        q_match = _QUALITY_START_RE.search(normalized)
        if q_match and q_match.start() > 0:
            raw_title = normalized[: q_match.start()]
            tail = normalized[q_match.start() :].strip()
        else:
            raw_title = normalized
            tail = ""

    clean_title = _clean_title_str(raw_title)
    if not clean_title:
        clean_title = _clean_title_str(normalized)

    quality = _extract_quality_details(tail)
    return {
        "clean_title": clean_title,
        "year": year,
        "tail_tags": tail,
        **quality,
    }


def build_torrent_item(raw: dict) -> TorrentItem:
    info = parse_release_info(raw["raw_name"])
    return TorrentItem(
        raw_name=raw["raw_name"],
        display_name=raw.get("visible_name") or raw["raw_name"],
        clean_title=info["clean_title"],
        year=info["year"],
        tail_tags=info["tail_tags"],
        resolution=info["resolution"],
        source=info["source"],
        codec=info["codec"],
        audio_hdr=info["audio_hdr"],
        quality_summary=info["quality_summary"],
        quality_rank=info["quality_rank"],
        size_str=raw.get("size_str", ""),
        size_bytes=raw.get("size_bytes", 0),
        seeders=raw.get("seeders", 0),
        leechers=raw.get("leechers", 0),
        added=raw.get("added", ""),
        torrent_url=raw.get("torrent_url", ""),
        magnet_url=raw.get("magnet_url", ""),
        detail_url=raw.get("detail_url", ""),
        infohash=raw.get("infohash", ""),
    )


def _make_token_regex(tag: str) -> re.Pattern[str]:
    escaped = re.escape(tag.strip())
    # Match bounded by start/end or non-alphanumeric separator (allow hyphen/space/dot/brackets)
    return re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.I)


def prefilter_torrent(item: TorrentItem, config: dict) -> Optional[str]:
    """Return a rejection reason string, or None if the torrent passes pre-filtering."""
    # 1. TV episodes accidentally in Movies category
    if config.get("exclude_tv_episodes", True):
        if _TV_EPISODE_RE.search(item.raw_name):
            return "tv_episode"

    # 2. Bad quality tags (CAM, TS, SCR, PreDVD, etc.) matched ONLY against tail_tags
    for tag in config.get("excluded_quality_tags", []):
        if not tag:
            continue
        if _make_token_regex(tag).search(item.tail_tags):
            return f"bad_quality:{tag}"

    # 3. Excluded languages (full name against raw_name)
    for lang in config.get("excluded_languages", []):
        if not lang:
            continue
        if _make_token_regex(lang).search(item.raw_name):
            return f"excluded_language:{lang}"

    # 4. Excluded language abbreviations ONLY inside [...] bracket groups in tail_tags
    abbrevs = [a for a in config.get("excluded_language_abbrevs", []) if a]
    if abbrevs and item.tail_tags:
        for bracket_content in _BRACKET_RE.findall(item.tail_tags):
            for abbr in abbrevs:
                if _make_token_regex(abbr).search(bracket_content):
                    return f"excluded_language:{abbr}"

    return None
