"""Movie metadata enrichment using IMDb, Stremio Cinemeta, and Rotten Tomatoes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import difflib
import gzip
import html
import json
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Optional
import urllib.parse
import urllib.request

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

IMDB_RATINGS_URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"
IMDB_SUGGEST_URL = "https://v3.sg.media-imdb.com/suggestion/x/{query}.json"
CINEMETA_META_URL = "https://v3-cinemeta.strem.io/meta/movie/{imdb_id}.json"
CINEMETA_SEARCH_URL = "https://v3-cinemeta.strem.io/catalog/movie/top/search={query}.json"
RT_SEARCH_URL = "https://www.rottentomatoes.com/search?search={query}"

_SKIP_IMDB_QIDS = {
    "tvSeries",
    "tvMiniSeries",
    "videoGame",
    "podcastSeries",
    "podcastEpisode",
    "tvEpisode",
    "musicVideo",
}

_RT_ROW_RE = re.compile(
    r"<search-page-media-row([^>]*)>(.*?)</search-page-media-row>", re.S | re.I
)
_RT_YEAR_ATTR_RE = re.compile(r'release-year="(\d{4})"', re.I)
_RT_HREF_RE = re.compile(r'href="(https://www\.rottentomatoes\.com/m/[^"]+)"', re.I)
_RT_NAME_RE = re.compile(r'data-qa="info-name"[^>]*>\s*(.*?)\s*</a>', re.S | re.I)
_RT_SCORECARD_RE = re.compile(
    r'<script[^>]+id="media-scorecard-json"[^>]*>(.*?)</script>', re.S | re.I
)
_LD_JSON_RE = re.compile(
    r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I
)
_TAG_RE = re.compile(r"<[^>]+>")
_ARTICLES_RE = re.compile(r"^(?:the|a|an)\s+")
_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


def _extract_trailer_url(cinemeta: dict[str, Any], title: str, year: Optional[int]) -> tuple[str, bool]:
    """Return (youtube_url, is_direct) from Cinemeta trailers or a YouTube search fallback."""
    trailers = cinemeta.get("trailers") if isinstance(cinemeta, dict) else None
    if isinstance(trailers, list):
        candidates: list[str] = []
        for entry in trailers:
            if not isinstance(entry, dict):
                continue
            source = str(entry.get("source") or "").strip()
            if not _YT_ID_RE.match(source):
                continue
            if str(entry.get("type") or "").strip().lower() == "trailer":
                return f"https://www.youtube.com/watch?v={source}", True
            candidates.append(source)
        if candidates:
            return f"https://www.youtube.com/watch?v={candidates[0]}", True

    query_parts = [title.strip()]
    if year:
        query_parts.append(str(year))
    query_parts.append("official trailer")
    query = urllib.parse.quote_plus(" ".join(p for p in query_parts if p))
    return f"https://www.youtube.com/results?search_query={query}", False


def normalize_title(title: str) -> str:
    t = html.unescape(title).lower().strip()
    t = t.replace("&", " and ")
    t = _PUNCT_RE.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = _ARTICLES_RE.sub("", t)
    return t


def title_similarity(a: str, b: str) -> float:
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    # Allow subtitle/base-title prefix match (e.g. "Ramayana" vs "Ramayana Rise of a Legend")
    shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(shorter) >= 5 and longer.startswith(shorter + " "):
        ratio = max(ratio, 0.78)
    return ratio


def _parse_year(value: Any) -> Optional[int]:
    if value is None:
        return None
    m = re.search(r"\b(19[2-9]\d|20[0-3]\d)\b", str(value))
    return int(m.group(1)) if m else None


def _parse_percent(value: Any) -> Optional[int]:
    if value is None:
        return None
    s = str(value).strip().rstrip("%")
    if not s or not s.isdigit():
        return None
    return int(s)


def _fetch_text(url: str, timeout: int = 18) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


class MetadataCache:
    """Thread-safe JSON cache with TTL for API/HTML lookups."""

    def __init__(self, path: Path, ttl_hours: float = 24.0, refresh: bool = False):
        self.path = path
        self.ttl_seconds = ttl_hours * 3600.0
        self.refresh = refresh
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, Any]] = {}
        self._dirty = False
        if not refresh and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._data = loaded
            except Exception:
                self._data = {}

    def get(self, key: str) -> tuple[bool, Any]:
        if self.refresh:
            return False, None
        now = time.time()
        with self._lock:
            entry = self._data.get(key)
            if not entry:
                return False, None
            ts = float(entry.get("ts", 0))
            if self.ttl_seconds > 0 and (now - ts) > self.ttl_seconds:
                return False, None
            return True, entry.get("value")

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = {"ts": time.time(), "value": value}
            self._dirty = True

    def save(self) -> None:
        with self._lock:
            if not self._dirty:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_fd, tmp_path = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
            try:
                with open(tmp_fd, "w", encoding="utf-8") as f:
                    json.dump(self._data, f, ensure_ascii=False)
                Path(tmp_path).replace(self.path)
                self._dirty = False
            except Exception:
                Path(tmp_path).unlink(missing_ok=True)
                raise


def _score_candidate(
    query_title: str,
    query_year: Optional[int],
    cand_title: str,
    cand_year: Optional[int],
    qid: Optional[str] = None,
) -> float:
    sim = title_similarity(query_title, cand_title)
    if sim < 0.62:
        return -1.0
    score = sim * 100.0
    if query_year and cand_year:
        diff = abs(query_year - cand_year)
        if diff == 0:
            score += 35.0
        elif diff == 1:
            score += 20.0
        elif diff == 2:
            score += 5.0
        else:
            score -= 40.0
    elif query_year and not cand_year:
        score -= 5.0

    if qid == "movie":
        score += 12.0
    elif qid in {"tvMovie", "video"}:
        score += 2.0
    return score


def _imdb_suggest(query: str, cache: MetadataCache) -> list[dict]:
    key = f"imdb_suggest:{query.lower()}"
    hit, val = cache.get(key)
    if hit:
        return val or []
    url = IMDB_SUGGEST_URL.format(query=urllib.parse.quote(query))
    try:
        raw = json.loads(_fetch_text(url))
        items = raw.get("d", []) if isinstance(raw, dict) else []
    except Exception:
        items = []
    cache.set(key, items)
    return items


def _find_best_imdb(title: str, year: Optional[int], cache: MetadataCache) -> Optional[dict]:
    queries = [f"{title} {year}"] if year else []
    queries.append(title)

    best_item: Optional[dict] = None
    best_score = -1.0

    for q in queries:
        items = _imdb_suggest(q, cache)
        for item in items:
            imdb_id = str(item.get("id", ""))
            if not imdb_id.startswith("tt"):
                continue
            qid = item.get("qid")
            if qid in _SKIP_IMDB_QIDS:
                continue
            cand_title = str(item.get("l", ""))
            cand_year = _parse_year(item.get("y"))
            score = _score_candidate(title, year, cand_title, cand_year, qid)
            if score > best_score:
                best_score = score
                best_item = item
        if best_item and best_score >= 100.0:
            break

    if best_item and best_score >= 70.0:
        img = best_item.get("i")
        poster = img.get("imageUrl", "") if isinstance(img, dict) else ""
        return {
            "imdb_id": best_item["id"],
            "title": best_item.get("l", title),
            "year": _parse_year(best_item.get("y")),
            "poster": poster,
        }
    return None


def _find_best_cinemeta_search(
    title: str, year: Optional[int], cache: MetadataCache
) -> Optional[dict]:
    key = f"cinemeta_search:{title.lower()}"
    hit, metas = cache.get(key)
    if not hit:
        url = CINEMETA_SEARCH_URL.format(query=urllib.parse.quote(title))
        try:
            raw = json.loads(_fetch_text(url))
            metas = raw.get("metas", []) if isinstance(raw, dict) else []
        except Exception:
            metas = []
        cache.set(key, metas)

    best_item: Optional[dict] = None
    best_score = -1.0
    for item in metas or []:
        imdb_id = str(item.get("imdb_id") or item.get("id") or "")
        if not imdb_id.startswith("tt"):
            continue
        cand_title = str(item.get("name", ""))
        cand_year = _parse_year(item.get("releaseInfo") or item.get("year"))
        score = _score_candidate(title, year, cand_title, cand_year, "movie")
        if score > best_score:
            best_score = score
            best_item = item

    if best_item and best_score >= 70.0:
        return {
            "imdb_id": best_item.get("imdb_id") or best_item.get("id"),
            "title": best_item.get("name", title),
            "year": _parse_year(best_item.get("releaseInfo") or best_item.get("year")),
            "poster": best_item.get("poster", ""),
        }
    return None


def _fetch_cinemeta_meta(imdb_id: str, cache: MetadataCache) -> dict:
    key = f"cinemeta_meta:{imdb_id}"
    hit, val = cache.get(key)
    if hit:
        return val or {}
    url = CINEMETA_META_URL.format(imdb_id=urllib.parse.quote(imdb_id))
    try:
        raw = json.loads(_fetch_text(url))
        meta = raw.get("meta", {}) if isinstance(raw, dict) else {}
    except Exception:
        meta = {}
    cache.set(key, meta)
    return meta


def parse_rt_search_html(body: str) -> list[dict]:
    results: list[dict] = []
    for attrs, inner in _RT_ROW_RE.findall(body):
        href_m = _RT_HREF_RE.search(inner)
        if not href_m:
            continue
        url = html.unescape(href_m.group(1)).strip()
        name_m = _RT_NAME_RE.search(inner)
        name = html.unescape(_TAG_RE.sub("", name_m.group(1))).strip() if name_m else ""
        year_m = _RT_YEAR_ATTR_RE.search(attrs)
        yr = int(year_m.group(1)) if year_m else None
        results.append({"url": url, "title": name, "year": yr})
    return results


def _rt_search(title: str, year: Optional[int], cache: MetadataCache, allow_loose: bool = False) -> Optional[dict]:
    key = f"rt_search:{title.lower()}"
    hit, rows = cache.get(key)
    if not hit:
        url = RT_SEARCH_URL.format(query=urllib.parse.quote(title))
        try:
            body = _fetch_text(url)
            rows = parse_rt_search_html(body)
        except Exception:
            rows = []
        cache.set(key, rows)

    best_row: Optional[dict] = None
    best_score = -1.0
    for row in rows or []:
        score = _score_candidate(title, year, row.get("title", ""), row.get("year"), "movie")
        if score > best_score:
            best_score = score
            best_row = row

    if best_row and best_score >= 70.0:
        return best_row

    # Working-title fallback: e.g. "Untitled Cliff Booth Movie" -> RT's top same-year match with token overlap
    if allow_loose and rows:
        query_words = {
            w for w in normalize_title(title).split()
            if len(w) >= 4 and w not in {"untitled", "movie", "film", "part"}
        }
        if len(query_words) >= 2:
            for row in rows[:5]:
                row_year = row.get("year")
                if year and row_year and abs(year - row_year) > 1:
                    continue
                row_words = set(normalize_title(row.get("title", "")).split())
                overlap = len(query_words & row_words)
                if overlap >= 2 and overlap / len(query_words) >= 0.66:
                    return row
    return None


def parse_rt_movie_html(body: str) -> dict:
    info: dict[str, Any] = {}
    sc_m = _RT_SCORECARD_RE.search(body)
    if sc_m:
        try:
            sc = json.loads(sc_m.group(1))
            aud = sc.get("audienceScore") or {}
            crit = sc.get("criticsScore") or {}
            info["rt_audience_score"] = _parse_percent(aud.get("scorePercent"))
            info["rt_audience_count"] = str(aud.get("bandedRatingCount") or "").strip()
            info["rt_audience_sentiment"] = str(aud.get("sentiment") or "").strip()
            info["rt_critics_score"] = _parse_percent(crit.get("scorePercent"))
            info["rt_critics_count"] = crit.get("reviewCount") or crit.get("ratingCount")
            info["rt_critics_sentiment"] = str(crit.get("sentiment") or "").strip()
            if sc.get("description"):
                info["description"] = html.unescape(str(sc["description"])).strip()
            if sc.get("primaryImageUrl"):
                info["poster"] = str(sc["primaryImageUrl"]).strip()
        except Exception:
            pass

    for ld_raw in _LD_JSON_RE.findall(body):
        try:
            ld = json.loads(ld_raw)
        except Exception:
            continue
        if isinstance(ld, dict) and ld.get("@type") == "Movie":
            date_val = ld.get("datePublished") or ld.get("dateCreated")
            if date_val and isinstance(date_val, str) and len(date_val) >= 10:
                info["release_date"] = date_val[:10]
            if not info.get("description") and ld.get("description"):
                info["description"] = html.unescape(str(ld["description"])).strip()
            if not info.get("poster") and isinstance(ld.get("image"), str):
                info["poster"] = ld["image"].strip()
            break
    return info


def _fetch_rt_scorecard(rt_url: str, cache: MetadataCache) -> dict:
    key = f"rt_page:{rt_url}"
    hit, val = cache.get(key)
    if hit:
        return val or {}
    try:
        body = _fetch_text(rt_url)
        info = parse_rt_movie_html(body)
    except Exception:
        info = {}
    cache.set(key, info)
    return info


def _split_countries(raw_country: Any) -> list[str]:
    if not raw_country:
        return []
    if isinstance(raw_country, list):
        return [str(c).strip() for c in raw_country if str(c).strip()]
    return [c.strip() for c in str(raw_country).split(",") if c.strip()]


def resolve_movie_metadata(clean_title: str, year: Optional[int], cache: MetadataCache) -> dict:
    """Resolve movie metadata from IMDb suggest, Cinemeta, and Rotten Tomatoes."""
    imdb_hit = _find_best_imdb(clean_title, year, cache)
    if not imdb_hit:
        imdb_hit = _find_best_cinemeta_search(clean_title, year, cache)

    rt_hit = _rt_search(clean_title, year, cache, allow_loose=not bool(imdb_hit))

    # If IMDb missed (e.g. working title) and RT found a canonical title, retry IMDb
    if not imdb_hit and rt_hit and rt_hit.get("title"):
        if normalize_title(rt_hit["title"]) != normalize_title(clean_title):
            imdb_hit = _find_best_imdb(rt_hit["title"], rt_hit.get("year") or year, cache)
            if not imdb_hit:
                imdb_hit = _find_best_cinemeta_search(
                    rt_hit["title"], rt_hit.get("year") or year, cache
                )

    imdb_id = imdb_hit["imdb_id"] if imdb_hit else ""
    cinemeta: dict[str, Any] = _fetch_cinemeta_meta(imdb_id, cache) if imdb_id else {}

    official_title = (
        str(cinemeta.get("name") or "").strip()
        or (imdb_hit.get("title") if imdb_hit else "")
        or (rt_hit.get("title") if rt_hit else "")
        or clean_title
    )
    official_year = (
        _parse_year(cinemeta.get("year") or cinemeta.get("releaseInfo"))
        or (imdb_hit.get("year") if imdb_hit else None)
        or (rt_hit.get("year") if rt_hit else None)
        or year
    )

    # Retry RT search with official Cinemeta title if initial search missed
    if not rt_hit and official_title and normalize_title(official_title) != normalize_title(clean_title):
        rt_hit = _rt_search(official_title, official_year, cache, allow_loose=False)

    rt_info: dict[str, Any] = _fetch_rt_scorecard(rt_hit["url"], cache) if rt_hit else {}

    released_iso = ""
    raw_released = cinemeta.get("released")
    if isinstance(raw_released, str) and len(raw_released) >= 10 and re.match(r"\d{4}-\d{2}-\d{2}", raw_released):
        released_iso = raw_released[:10]
    if not released_iso:
        released_iso = str(rt_info.get("release_date") or "")

    cinemeta_rating: Optional[float] = None
    raw_cm_rating = cinemeta.get("imdbRating")
    if raw_cm_rating not in (None, ""):
        try:
            cinemeta_rating = float(raw_cm_rating)
        except ValueError:
            cinemeta_rating = None

    genres_raw = cinemeta.get("genres") or cinemeta.get("genre") or []
    genres = [str(g).strip() for g in genres_raw if str(g).strip()] if isinstance(genres_raw, list) else []

    poster = (
        str(cinemeta.get("poster") or "").strip()
        or (str(imdb_hit.get("poster") or "").strip() if imdb_hit else "")
        or str(rt_info.get("poster") or "").strip()
    )
    background = str(cinemeta.get("background") or "").strip()
    description = (
        str(cinemeta.get("description") or "").strip()
        or str(rt_info.get("description") or "").strip()
    )
    trailer_url, trailer_is_direct = _extract_trailer_url(cinemeta, official_title, official_year)

    return {
        "imdb_id": imdb_id,
        "imdb_url": f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else "",
        "title": official_title,
        "year": official_year,
        "release_date": released_iso,
        "countries": _split_countries(cinemeta.get("country")),
        "genres": genres,
        "runtime": str(cinemeta.get("runtime") or "").strip(),
        "description": description,
        "poster": poster,
        "background": background,
        "trailer_url": trailer_url,
        "trailer_is_direct": trailer_is_direct,
        "imdb_rating": cinemeta_rating,
        "imdb_votes": None,
        "rt_url": rt_hit["url"] if rt_hit else "",
        "rt_audience_score": rt_info.get("rt_audience_score"),
        "rt_audience_count": str(rt_info.get("rt_audience_count") or ""),
        "rt_audience_sentiment": str(rt_info.get("rt_audience_sentiment") or ""),
        "rt_critics_score": rt_info.get("rt_critics_score"),
        "rt_critics_count": rt_info.get("rt_critics_count"),
        "rt_critics_sentiment": str(rt_info.get("rt_critics_sentiment") or ""),
    }


def enrich_candidates(
    candidates: list[tuple[str, str, Optional[int]]],
    cache: MetadataCache,
    max_workers: int = 6,
) -> dict[str, dict]:
    """Enrich unique (group_key, clean_title, year) tuples concurrently."""
    results: dict[str, dict] = {}
    if not candidates:
        return results

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        future_map = {
            pool.submit(resolve_movie_metadata, title, year, cache): key
            for key, title, year in candidates
        }
        for future in as_completed(future_map):
            key = future_map[future]
            try:
                results[key] = future.result()
            except Exception as exc:
                results[key] = {
                    "imdb_id": "",
                    "imdb_url": "",
                    "title": key,
                    "year": None,
                    "release_date": "",
                    "countries": [],
                    "genres": [],
                    "runtime": "",
                    "description": "",
                    "poster": "",
                    "background": "",
                    "trailer_url": "",
                    "trailer_is_direct": False,
                    "imdb_rating": None,
                    "imdb_votes": None,
                    "rt_url": "",
                    "rt_audience_score": None,
                    "rt_audience_count": "",
                    "rt_audience_sentiment": "",
                    "rt_critics_score": None,
                    "rt_critics_count": None,
                    "rt_critics_sentiment": "",
                    "error": str(exc),
                }
    cache.save()
    return results


def _ensure_imdb_ratings_file(cache_dir: Path, ttl_hours: float, refresh: bool) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    gz_path = cache_dir / "title.ratings.tsv.gz"
    stale = True
    if not refresh and gz_path.exists():
        age_seconds = time.time() - gz_path.stat().st_mtime
        if age_seconds <= ttl_hours * 3600.0 and gz_path.stat().st_size > 100_000:
            stale = False

    if stale:
        req = urllib.request.Request(IMDB_RATINGS_URL, headers={"User-Agent": DEFAULT_UA})
        tmp_fd, tmp_path = tempfile.mkstemp(dir=cache_dir, suffix=".tsv.gz.tmp")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_fd, "wb") as out:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            Path(tmp_path).replace(gz_path)
        except Exception:
            Path(tmp_path).unlink(missing_ok=True)
            if not gz_path.exists():
                raise
    return gz_path


def load_imdb_ratings(
    imdb_ids: set[str],
    cache_dir: Path,
    ttl_hours: float = 24.0,
    refresh: bool = False,
) -> dict[str, tuple[float, int]]:
    """Stream official IMDb title.ratings.tsv.gz and extract ratings for target IDs."""
    targets = {tid for tid in imdb_ids if tid and tid.startswith("tt")}
    if not targets:
        return {}

    gz_path = _ensure_imdb_ratings_file(cache_dir, ttl_hours, refresh)
    found: dict[str, tuple[float, int]] = {}
    with gzip.open(gz_path, "rt", encoding="utf-8", errors="ignore") as f:
        header = next(f, None)
        _ = header
        for line in f:
            tab = line.find("\t")
            if tab <= 0:
                continue
            tconst = line[:tab]
            if tconst in targets:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 3:
                    try:
                        found[tconst] = (float(parts[1]), int(parts[2]))
                    except ValueError:
                        pass
                if len(found) == len(targets):
                    break
    return found


def is_excluded_country(countries: list[str], config: dict) -> Optional[str]:
    """Return the matched excluded country name, or None if allowed."""
    excluded_list = [str(c).strip() for c in config.get("excluded_countries", []) if str(c).strip()]
    if not excluded_list or not countries:
        return None
    excluded_map = {c.lower(): c for c in excluded_list}
    mode = str(config.get("exclude_country_mode", "primary")).lower().strip()

    cleaned = [c.strip() for c in countries if c.strip()]
    if not cleaned:
        return None

    if mode == "any":
        for country in cleaned:
            if country.lower() in excluded_map:
                return country
        return None

    # Default "primary": exclude if first country is excluded OR all countries are excluded
    if cleaned[0].lower() in excluded_map:
        return cleaned[0]
    if all(c.lower() in excluded_map for c in cleaned):
        return cleaned[0]
    return None
