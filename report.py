"""Self-contained local HTML report generator following Modern Web Guidance."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import html
import re
from typing import Any
import urllib.parse


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _safe_url(url: str) -> str:
    u = (url or "").strip()
    if u.startswith(("https://", "http://", "magnet:?")):
        return _esc(u)
    return ""


def _format_date(iso_date: str, fallback_year: Any) -> tuple[str, str]:
    """Return (display_date, sort_value)."""
    if iso_date and re.match(r"^\d{4}-\d{2}-\d{2}$", iso_date):
        y, m, d = iso_date.split("-")
        return f"{d}.{m}.{y}", iso_date
    if fallback_year:
        ys = str(fallback_year).strip()
        if re.match(r"^\d{4}$", ys):
            return ys, f"{ys}-00-00"
    return "—", ""


def _format_votes(votes: Any) -> str:
    if votes is None:
        return ""
    try:
        n = int(votes)
    except (TypeError, ValueError):
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M голосов"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K голосов" if n < 100_000 else f"{round(n / 1_000)}K голосов"
    return f"{n} голосов"


def _imdb_badge_class(rating: float | None) -> str:
    if rating is None:
        return "badge-muted"
    if rating >= 7.5:
        return "badge-great"
    if rating >= 6.5:
        return "badge-good"
    if rating >= 5.5:
        return "badge-mid"
    return "badge-low"


def _rt_badge_class(score: int | None) -> str:
    if score is None:
        return "badge-muted"
    if score >= 80:
        return "badge-great"
    if score >= 60:
        return "badge-good"
    if score >= 45:
        return "badge-mid"
    return "badge-low"


def _res_badge_class(resolution: str) -> str:
    if resolution == "2160p":
        return "res-4k"
    if resolution == "1080p":
        return "res-1080"
    if resolution == "720p":
        return "res-720"
    return "res-sd"


def _reason_label(reason: str) -> str:
    if reason == "tv_episode":
        return "Сериалы / эпизоды"
    if reason.startswith("bad_quality:"):
        return "CAM / TS / Screener"
    if reason.startswith("excluded_language:"):
        return "Исключённые языки"
    if reason.startswith("excluded_country:"):
        return "Исключённые страны"
    if reason.startswith("min_"):
        return "Фильтры рейтинга / года"
    return reason


def _build_nested_torrents_table(
    torrents: list[dict[str, Any]],
    movie_title: str = "",
    stream_base: str = "http://127.0.0.1:8787",
) -> str:
    rows_html: list[str] = []
    for t in torrents:
        res = t.get("resolution") or "SD"
        res_cls = _res_badge_class(res)
        tags: list[str] = [f'<span class="q-badge {res_cls}">{_esc(res)}</span>']
        if t.get("source"):
            tags.append(f'<span class="q-tag">{_esc(t["source"])}</span>')
        if t.get("codec"):
            tags.append(f'<span class="q-tag">{_esc(t["codec"])}</span>')
        for extra in t.get("audio_hdr") or []:
            tags.append(f'<span class="q-tag q-extra">{_esc(extra)}</span>')

        raw_name = t.get("raw_name") or t.get("display_name") or ""
        size_str = t.get("size_str") or "—"
        seeders = int(t.get("seeders") or 0)
        leechers = int(t.get("leechers") or 0)
        added = t.get("added") or ""
        tor_url = _safe_url(t.get("torrent_url") or "")
        raw_mag = (t.get("magnet_url") or "").strip()
        mag_url = _safe_url(raw_mag)

        links_parts: list[str] = []
        if mag_url:
            watch_qs = urllib.parse.urlencode(
                {
                    "magnet": raw_mag,
                    "title": movie_title or raw_name,
                    "release": raw_name,
                }
            )
            watch_url = _safe_url(f"{stream_base.rstrip('/')}/watch?{watch_qs}")
            if watch_url:
                links_parts.append(
                    f'<a class="dl-btn dl-watch" href="{watch_url}" target="_blank" '
                    f'rel="noopener noreferrer" title="Открыть предпросмотр видео с перемоткой">▶ Смотреть</a>'
                )
        if tor_url:
            links_parts.append(
                f'<a class="dl-btn dl-torrent" href="{tor_url}" rel="noopener noreferrer" '
                f'title="Скачать .torrent файл">.torrent</a>'
            )
        if mag_url:
            links_parts.append(
                f'<a class="dl-btn dl-magnet" href="{mag_url}" '
                f'title="Открыть magnet-ссылку в торрент-клиенте">Magnet</a>'
            )
            links_parts.append(
                f'<button type="button" class="dl-btn dl-copy" data-magnet="{mag_url}" '
                f'title="Скопировать magnet-ссылку" aria-label="Скопировать magnet-ссылку">📋</button>'
            )

        added_html = f'<div class="t-added">{_esc(added)}</div>' if added else ""
        rows_html.append(
            "<tr>"
            f'<td class="st-quality"><div class="q-wrap" title="{_esc(raw_name)}">{"".join(tags)}</div>{added_html}</td>'
            f'<td class="st-size">{_esc(size_str)}</td>'
            f'<td class="st-seed" title="Сидеры">{seeders:,}</td>'
            f'<td class="st-leech" title="Личеры">{leechers:,}</td>'
            f'<td class="st-links"><div class="dl-group">{"".join(links_parts)}</div></td>'
            "</tr>"
        )

    return (
        '<table class="sub-table">'
        "<thead><tr>"
        '<th scope="col">Качество</th>'
        '<th scope="col">Размер</th>'
        '<th scope="col">Сиды</th>'
        '<th scope="col">Личи</th>'
        '<th scope="col">Ссылки</th>'
        "</tr></thead>"
        f'<tbody>{"".join(rows_html)}</tbody>'
        "</table>"
    )


def _build_movie_row(movie: dict[str, Any], stream_base: str = "http://127.0.0.1:8787") -> str:
    title = movie.get("title") or "Без названия"
    year = movie.get("year")
    release_display, release_sort = _format_date(movie.get("release_date") or "", year)

    imdb_id = movie.get("imdb_id") or ""
    imdb_url = _safe_url(movie.get("imdb_url") or "")
    imdb_rating = movie.get("imdb_rating")
    imdb_votes = movie.get("imdb_votes")
    imdb_sort = f"{float(imdb_rating):.2f}" if imdb_rating is not None else ""

    rt_url = _safe_url(movie.get("rt_url") or "")
    rt_aud = movie.get("rt_audience_score")
    rt_aud_cnt = movie.get("rt_audience_count") or ""
    rt_crit = movie.get("rt_critics_score")
    rt_sort = str(int(rt_aud)) if rt_aud is not None else ""

    countries = movie.get("countries") or []
    countries_str = ", ".join(countries)
    genres = movie.get("genres") or []
    genres_str = ", ".join(genres[:4])
    runtime = movie.get("runtime") or ""
    description = movie.get("description") or "Описание отсутствует."
    poster_url = _safe_url(movie.get("poster") or "")
    bg_url = _safe_url(movie.get("background") or "")

    torrents = movie.get("torrents") or []
    max_seeders = max((int(t.get("seeders") or 0) for t in torrents), default=0)
    resolutions = {t.get("resolution") or "SD" for t in torrents}
    has_4k = "1" if "2160p" in resolutions else "0"
    has_1080 = "1" if ("1080p" in resolutions or "2160p" in resolutions) else "0"

    # Media thumbnails
    preview_src = bg_url or poster_url
    poster_html = (
        f'<img class="poster-img" src="{poster_url}" alt="Постер {_esc(title)}" loading="lazy" decoding="async">'
        if poster_url
        else '<div class="poster-placeholder" aria-hidden="true">🎬</div>'
    )

    title_inner = (
        f'<a class="movie-title" href="{imdb_url}" target="_blank" rel="noopener noreferrer">{_esc(title)}</a>'
        if imdb_url
        else f'<span class="movie-title">{_esc(title)}</span>'
    )
    if imdb_id:
        imdb_chip = f'<span class="meta-chip">{_esc(imdb_id)}</span>'
    else:
        imdb_chip = '<span class="meta-chip meta-warn">IMDb не найден</span>'

    meta_bits: list[str] = []
    if runtime:
        meta_bits.append(f"<span>{_esc(runtime)}</span>")
    if countries_str:
        meta_bits.append(f"<span>{_esc(countries_str)}</span>")
    if genres_str:
        meta_bits.append(f'<span class="meta-genres">{_esc(genres_str)}</span>')

    trailer_url = _safe_url(movie.get("trailer_url") or "")
    trailer_is_direct = bool(movie.get("trailer_is_direct"))
    trailer_html = ""
    if trailer_url:
        trailer_label = "▶ Трейлер на YouTube" if trailer_is_direct else "🔍 Найти трейлер на YouTube"
        trailer_html = (
            f'<div class="trailer-line">'
            f'<a class="trailer-btn" href="{trailer_url}" target="_blank" rel="noopener noreferrer">'
            f"{trailer_label}</a></div>"
        )

    movie_cell = (
        '<th scope="row" class="col-movie" '
        f'data-value="{_esc(title)}">'
        '<div class="movie-card">'
        f'<button type="button" class="thumb-btn poster-btn" '
        f'data-full-img="{preview_src}" data-poster="{poster_url}" data-title="{_esc(title)}" '
        f'{"disabled" if not preview_src else ""} title="Увеличить изображение">'
        f"{poster_html}</button>"
        '<div class="movie-info">'
        f'<div class="title-line">{title_inner}</div>'
        f'<div class="meta-line">{ " · ".join(meta_bits) }</div>'
        f'<div class="chip-line">{imdb_chip}'
        + (f'<span class="meta-chip">{len(torrents)} раздач(и)</span>' if len(torrents) > 1 else "")
        + "</div>"
        f"{trailer_html}"
        "</div>"
        "</div>"
        "</th>"
    )

    # IMDb rating cell
    if imdb_rating is not None:
        rating_text = f"{float(imdb_rating):.1f}"
        votes_text = _format_votes(imdb_votes)
        badge_html = f'<span class="score-badge {_imdb_badge_class(float(imdb_rating))}">★ {_esc(rating_text)}</span>'
        if imdb_url:
            badge_html = f'<a class="score-link" href="{imdb_url}" target="_blank" rel="noopener noreferrer">{badge_html}</a>'
        imdb_cell = (
            f'<td class="col-score" data-value="{_esc(imdb_sort)}">'
            f"{badge_html}"
            + (f'<div class="score-sub">{_esc(votes_text)}</div>' if votes_text else "")
            + "</td>"
        )
    else:
        imdb_cell = '<td class="col-score" data-value=""><span class="score-badge badge-muted">—</span><div class="score-sub">нет оценки</div></td>'

    # Rotten Tomatoes cell: Audience PRIMARY, Critics tiny in parentheses
    if rt_aud is not None or rt_crit is not None:
        if rt_aud is not None:
            aud_badge = f'<span class="score-badge {_rt_badge_class(int(rt_aud))}">🍿 {int(rt_aud)}%</span>'
        else:
            aud_badge = '<span class="score-badge badge-muted">🍿 —</span>'
        if rt_url:
            aud_badge = f'<a class="score-link" href="{rt_url}" target="_blank" rel="noopener noreferrer">{aud_badge}</a>'
        aud_sub = (
            f'<div class="score-sub">{_esc(rt_aud_cnt)}</div>'
            if rt_aud_cnt
            else '<div class="score-sub">оценка зрителей</div>'
        )
        crit_html = (
            f'<div class="rt-critics">(критики: {int(rt_crit)}%)</div>'
            if rt_crit is not None
            else '<div class="rt-critics">(критики: —)</div>'
        )
        rt_cell = (
            f'<td class="col-score" data-value="{_esc(rt_sort)}">'
            f"{aud_badge}{aud_sub}{crit_html}</td>"
        )
    else:
        rt_cell = '<td class="col-score" data-value=""><span class="score-badge badge-muted">—</span><div class="score-sub">нет на RT</div></td>'

    search_blob = " ".join(
        [title, description, countries_str, genres_str, str(year or ""), imdb_id]
    ).lower()

    return (
        "<tr "
        f'data-search="{_esc(search_blob)}" '
        f'data-imdb="{_esc(imdb_sort)}" '
        f'data-rt="{_esc(rt_sort)}" '
        f'data-year="{_esc(year or "")}" '
        f'data-has-4k="{has_4k}" '
        f'data-has-1080="{has_1080}" '
        f'data-seeders="{max_seeders}">'
        f"{movie_cell}"
        f'<td class="col-date" data-value="{_esc(release_sort)}"><span class="date-val">{_esc(release_display)}</span></td>'
        f"{imdb_cell}"
        f"{rt_cell}"
        f'<td class="col-desc"><p class="desc-text">{_esc(description)}</p></td>'
        f'<td class="col-torrents" data-value="{max_seeders}">{_build_nested_torrents_table(torrents, movie_title=title, stream_base=stream_base)}</td>'
        "</tr>"
    )


def _build_audit_section(excluded_items: list[dict[str, str]]) -> str:
    if not excluded_items:
        return ""
    counts = Counter(_reason_label(item.get("reason", "")) for item in excluded_items)
    summary_pills = " · ".join(
        f"<strong>{_esc(label)}:</strong> {cnt}" for label, cnt in counts.most_common()
    )
    rows = "".join(
        "<tr>"
        f'<td class="audit-reason">{_esc(_reason_label(item.get("reason", "")))} '
        f'<span class="audit-raw-reason">({_esc(item.get("reason", ""))})</span></td>'
        f'<td>{_esc(item.get("name", ""))}</td>'
        "</tr>"
        for item in excluded_items
    )
    return (
        '<details class="audit-panel">'
        f"<summary>Отфильтровано ({len(excluded_items)}) — {summary_pills}</summary>"
        '<div class="audit-body">'
        '<table class="audit-table"><thead><tr><th scope="col">Причина</th><th scope="col">Название</th></tr></thead>'
        f"<tbody>{rows}</tbody></table>"
        "</div>"
        "</details>"
    )


def render_report(
    movies: list[dict[str, Any]],
    stats: dict[str, Any],
    excluded_items: list[dict[str, str]],
    source_url: str,
    config: dict[str, Any],
) -> str:
    """Render complete self-contained HTML report."""
    generated_at = datetime.now().strftime("%d.%m.%Y %H:%M")

    # Initial sort: IMDb descending, unrated last, tie-break by RT audience then max seeders
    sorted_movies = sorted(
        movies,
        key=lambda m: (
            m.get("imdb_rating") is not None,
            float(m["imdb_rating"]) if m.get("imdb_rating") is not None else -1.0,
            int(m["rt_audience_score"]) if m.get("rt_audience_score") is not None else -1,
            max((int(t.get("seeders") or 0) for t in (m.get("torrents") or [])), default=0),
        ),
        reverse=True,
    )

    stream_cfg = config.get("stream_server") or {}
    stream_host = str(stream_cfg.get("host") or "127.0.0.1")
    stream_port = int(stream_cfg.get("port") or 8787)
    stream_base = f"http://{stream_host}:{stream_port}"

    movie_rows_html = "\n".join(_build_movie_row(m, stream_base=stream_base) for m in sorted_movies)
    audit_html = _build_audit_section(excluded_items)

    total_scraped = int(stats.get("total_scraped") or 0)
    kept_torrents = int(stats.get("kept_torrents") or 0)
    unique_movies = len(sorted_movies)
    excluded_count = len(excluded_items)
    excluded_countries = ", ".join(config.get("excluded_countries") or []) or "нет"

    threshold_bits: list[str] = []
    if config.get("min_imdb_rating") is not None:
        threshold_bits.append(f"IMDb ≥ {config['min_imdb_rating']}")
    if config.get("min_rt_audience") is not None:
        threshold_bits.append(f"RT зрители ≥ {config['min_rt_audience']}%")
    thresholds_html = f" · Пороги: {_esc(' · '.join(threshold_bits))}" if threshold_bits else ""

    safe_source_url = _safe_url(source_url)
    source_link = (
        f'<a href="{safe_source_url}" target="_blank" rel="noopener noreferrer">{_esc(source_url)}</a>'
        if safe_source_url
        else _esc(source_url)
    )

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>LimeTorrents — Анализ фильмов ({_esc(generated_at)})</title>
  <style>
    :root {{
      --bg-light: #f4f6f9;
      --bg-dark: #0e1116;
      --surface-light: #ffffff;
      --surface-dark: #161b22;
      --surface-alt-light: #f8fafc;
      --surface-alt-dark: #1c222b;
      --border-light: #dce2ea;
      --border-dark: #2c3543;
      --text-light: #17202b;
      --text-dark: #e6edf3;
      --muted-light: #5c6b7a;
      --muted-dark: #93a1b1;
      --accent-light: #1d5fd6;
      --accent-dark: #58a6ff;
      --accent-soft-light: #e8f0fe;
      --accent-soft-dark: #1a2d47;
      --good-bg-light: #dcfce7;
      --good-bg-dark: #123322;
      --good-fg-light: #166534;
      --good-fg-dark: #6ee7a0;
      --great-bg-light: #bbf7d0;
      --great-bg-dark: #134028;
      --great-fg-light: #14532d;
      --great-fg-dark: #86efac;
      --mid-bg-light: #fef3c7;
      --mid-bg-dark: #3a2e12;
      --mid-fg-light: #92400e;
      --mid-fg-dark: #fcd34d;
      --low-bg-light: #fee2e2;
      --low-bg-dark: #3f181a;
      --low-fg-light: #991b1b;
      --low-fg-dark: #fca5a5;
      --seed-light: #15803d;
      --seed-dark: #4ade80;
      --leech-light: #b45309;
      --leech-dark: #fbbf24;
      --scrollbar-track-light: #ebeff4;
      --scrollbar-track-dark: #181e26;
      --scrollbar-thumb-light: #8f9cad;
      --scrollbar-thumb-dark: #526074;

      --bg: var(--bg-light);
      --surface: var(--surface-light);
      --surface-alt: var(--surface-alt-light);
      --border: var(--border-light);
      --text: var(--text-light);
      --muted: var(--muted-light);
      --accent: var(--accent-light);
      --accent-soft: var(--accent-soft-light);
      --good-bg: var(--good-bg-light);
      --good-fg: var(--good-fg-light);
      --great-bg: var(--great-bg-light);
      --great-fg: var(--great-fg-light);
      --mid-bg: var(--mid-bg-light);
      --mid-fg: var(--mid-fg-light);
      --low-bg: var(--low-bg-light);
      --low-fg: var(--low-fg-light);
      --seed: var(--seed-light);
      --leech: var(--leech-light);
      --scrollbar-track: var(--scrollbar-track-light);
      --scrollbar-thumb: var(--scrollbar-thumb-light);

      color-scheme: light dark;
      accent-color: var(--accent);
      scrollbar-color: var(--scrollbar-thumb) var(--scrollbar-track);
    }}

    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: var(--bg-dark);
        --surface: var(--surface-dark);
        --surface-alt: var(--surface-alt-dark);
        --border: var(--border-dark);
        --text: var(--text-dark);
        --muted: var(--muted-dark);
        --accent: var(--accent-dark);
        --accent-soft: var(--accent-soft-dark);
        --good-bg: var(--good-bg-dark);
        --good-fg: var(--good-fg-dark);
        --great-bg: var(--great-bg-dark);
        --great-fg: var(--great-fg-dark);
        --mid-bg: var(--mid-bg-dark);
        --mid-fg: var(--mid-fg-dark);
        --low-bg: var(--low-bg-dark);
        --low-fg: var(--low-fg-dark);
        --seed: var(--seed-dark);
        --leech: var(--leech-dark);
        --scrollbar-track: var(--scrollbar-track-dark);
        --scrollbar-thumb: var(--scrollbar-thumb-dark);
      }}
    }}

    @supports (color: light-dark(white, black)) {{
      :root {{
        --bg: light-dark(var(--bg-light), var(--bg-dark));
        --surface: light-dark(var(--surface-light), var(--surface-dark));
        --surface-alt: light-dark(var(--surface-alt-light), var(--surface-alt-dark));
        --border: light-dark(var(--border-light), var(--border-dark));
        --text: light-dark(var(--text-light), var(--text-dark));
        --muted: light-dark(var(--muted-light), var(--muted-dark));
        --accent: light-dark(var(--accent-light), var(--accent-dark));
        --accent-soft: light-dark(var(--accent-soft-light), var(--accent-soft-dark));
        --good-bg: light-dark(var(--good-bg-light), var(--good-bg-dark));
        --good-fg: light-dark(var(--good-fg-light), var(--good-fg-dark));
        --great-bg: light-dark(var(--great-bg-light), var(--great-bg-dark));
        --great-fg: light-dark(var(--great-fg-light), var(--great-fg-dark));
        --mid-bg: light-dark(var(--mid-bg-light), var(--mid-bg-dark));
        --mid-fg: light-dark(var(--mid-fg-light), var(--mid-fg-dark));
        --low-bg: light-dark(var(--low-bg-light), var(--low-bg-dark));
        --low-fg: light-dark(var(--low-fg-light), var(--low-fg-dark));
        --seed: light-dark(var(--seed-light), var(--seed-dark));
        --leech: light-dark(var(--leech-light), var(--leech-dark));
        --scrollbar-track: light-dark(var(--scrollbar-track-light), var(--scrollbar-track-dark));
        --scrollbar-thumb: light-dark(var(--scrollbar-thumb-light), var(--scrollbar-thumb-dark));
      }}
    }}

    :root[data-theme="light"] {{
      color-scheme: light;
    }}
    :root[data-theme="dark"] {{
      color-scheme: dark;
    }}

    *, *::before, *::after {{
      box-sizing: border-box;
    }}

    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
      font-size: 14px;
    }}

    .sr-only {{
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
      border: 0;
    }}

    .page-header {{
      max-inline-size: 1680px;
      margin: 0 auto;
      padding: 20px 20px 12px;
      display: flex;
      flex-wrap: wrap;
      align-items: flex-start;
      justify-content: space-between;
      gap: 12px;
    }}

    .page-header h1 {{
      margin: 0 0 4px;
      font-size: 1.35rem;
      letter-spacing: -0.015em;
    }}

    .subtitle {{
      margin: 0;
      color: var(--muted);
      font-size: 0.86rem;
    }}

    .subtitle a {{
      color: var(--accent);
      text-decoration: none;
    }}
    .subtitle a:hover {{
      text-decoration: underline;
    }}

    .header-right {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }}

    .stat-pill {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 4px 12px;
      font-size: 0.82rem;
      color: var(--muted);
      white-space: nowrap;
    }}
    .stat-pill strong {{
      color: var(--text);
    }}

    .theme-btn {{
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 5px 11px;
      font: inherit;
      font-size: 0.82rem;
      cursor: pointer;
    }}
    .theme-btn:hover {{
      background: var(--surface-alt);
    }}

    .controls-bar {{
      max-inline-size: 1680px;
      margin: 0 auto 14px;
      padding: 0 20px;
    }}

    .controls-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px 14px;
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      align-items: flex-end;
    }}

    .filter-group {{
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-inline-size: 110px;
    }}

    .filter-search {{
      flex: 1 1 240px;
    }}

    .filter-group label {{
      font-size: 0.75rem;
      font-weight: 600;
      color: var(--muted);
    }}

    .filter-group input,
    .filter-group select {{
      background: var(--surface-alt);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 6px 9px;
      font: inherit;
      font-size: 0.86rem;
      min-block-size: 34px;
    }}

    .reset-btn {{
      background: transparent;
      color: var(--accent);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 6px 12px;
      min-block-size: 34px;
      font: inherit;
      font-size: 0.84rem;
      cursor: pointer;
    }}
    .reset-btn:hover {{
      background: var(--accent-soft);
    }}

    .visible-count {{
      margin-inline-start: auto;
      font-size: 0.84rem;
      color: var(--muted);
      padding-block-end: 6px;
      white-space: nowrap;
    }}

    .main-wrap {{
      max-inline-size: 1680px;
      margin: 0 auto 24px;
      padding: 0 20px;
    }}

    .table-wrapper {{
      overflow: auto;
      max-inline-size: 100%;
      max-block-size: min(82vh, 1100px);
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      container-type: inline-size;
    }}

    @supports not (scrollbar-color: auto) {{
      .table-wrapper {{
        scrollbar-width: auto;
      }}
      .table-wrapper::-webkit-scrollbar {{
        width: 10px;
        height: 10px;
      }}
      .table-wrapper::-webkit-scrollbar-thumb {{
        background: var(--scrollbar-thumb);
        border-radius: 6px;
      }}
      .table-wrapper::-webkit-scrollbar-track {{
        background: var(--scrollbar-track);
      }}
    }}

    table#movies-table {{
      width: 100%;
      min-inline-size: 1120px;
      border-collapse: separate;
      border-spacing: 0;
    }}

    #movies-table > thead {{
      position: sticky;
      inset-block-start: 0;
      z-index: 3;
      background: var(--surface-alt);
    }}

    #movies-table > thead th {{
      text-align: left;
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
      font-weight: 700;
      border-bottom: 1px solid var(--border);
      padding: 10px 12px;
      white-space: nowrap;
    }}

    #movies-table > thead th:has(> button) {{
      padding: 0;
    }}

    #movies-table > thead th > button {{
      width: 100%;
      min-block-size: 40px;
      padding: 10px 12px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      background: transparent;
      border: 0;
      color: inherit;
      font: inherit;
      text-transform: inherit;
      letter-spacing: inherit;
      cursor: pointer;
    }}

    #movies-table > thead th > button:hover {{
      color: var(--text);
      background: var(--accent-soft);
    }}

    #movies-table > thead th > button:focus-visible,
    .thumb-btn:focus-visible,
    .dl-btn:focus-visible,
    .theme-btn:focus-visible,
    .reset-btn:focus-visible {{
      outline: 2px solid var(--accent);
      outline-offset: -2px;
    }}

    .sort-icon::after {{
      content: "↕";
      opacity: 0.35;
      font-size: 0.85em;
    }}
    th[aria-sort="ascending"] .sort-icon::after {{
      content: "↑";
      opacity: 1;
      color: var(--accent);
    }}
    th[aria-sort="descending"] .sort-icon::after {{
      content: "↓";
      opacity: 1;
      color: var(--accent);
    }}

    #movies-table > tbody > tr > th,
    #movies-table > tbody > tr > td {{
      vertical-align: top;
      padding: 12px;
      border-bottom: 1px solid var(--border);
    }}

    #movies-table > tbody > tr:last-child > th,
    #movies-table > tbody > tr:last-child > td {{
      border-bottom: 0;
    }}

    #movies-table > tbody > tr:hover > th,
    #movies-table > tbody > tr:hover > td {{
      background: var(--surface-alt);
    }}

    .col-movie {{
      min-inline-size: 310px;
      max-inline-size: 380px;
      text-align: left;
      font-weight: normal;
      position: sticky;
      inset-inline-start: 0;
      z-index: 1;
      background: var(--surface);
    }}

    .movie-card {{
      display: flex;
      gap: 12px;
      align-items: flex-start;
    }}

    .thumb-btn {{
      border: 1px solid var(--border);
      background: var(--surface-alt);
      padding: 0;
      border-radius: 7px;
      overflow: hidden;
      cursor: pointer;
      position: relative;
      flex-shrink: 0;
    }}
    .thumb-btn:disabled {{
      cursor: default;
    }}

    .poster-btn {{
      width: 68px;
      height: 100px;
    }}

    .poster-img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}

    .poster-placeholder {{
      width: 100%;
      height: 100%;
      display: grid;
      place-items: center;
      font-size: 1.5rem;
      color: var(--muted);
    }}

    .movie-info {{
      min-width: 0;
      flex: 1;
    }}

    .movie-title {{
      font-size: 0.98rem;
      font-weight: 700;
      color: var(--text);
      text-decoration: none;
      display: inline-block;
      line-height: 1.25;
    }}
    a.movie-title:hover {{
      color: var(--accent);
      text-decoration: underline;
    }}

    .meta-line {{
      margin-top: 4px;
      font-size: 0.78rem;
      color: var(--muted);
      line-height: 1.35;
    }}

    .meta-genres {{
      font-style: italic;
    }}

    .chip-line {{
      margin-top: 5px;
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
    }}

    .meta-chip {{
      font-size: 0.71rem;
      padding: 1px 6px;
      border-radius: 999px;
      border: 1px solid var(--border);
      color: var(--muted);
      background: var(--surface-alt);
    }}

    .meta-warn {{
      color: var(--mid-fg);
      background: var(--mid-bg);
      border-color: transparent;
    }}

    .trailer-line {{
      margin-top: 6px;
    }}

    .trailer-btn {{
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 3px 9px;
      border-radius: 6px;
      font-size: 0.76rem;
      font-weight: 600;
      text-decoration: none;
      background: var(--low-bg);
      color: var(--low-fg);
      border: 1px solid transparent;
    }}
    .trailer-btn:hover {{
      border-color: var(--low-fg);
      filter: brightness(0.97);
    }}
    .trailer-btn:focus-visible {{
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }}

    .col-date {{
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
      min-inline-size: 108px;
    }}

    .date-val {{
      font-weight: 600;
      font-size: 0.88rem;
    }}

    .col-score {{
      min-inline-size: 112px;
      white-space: nowrap;
    }}

    .score-link {{
      text-decoration: none;
      display: inline-block;
    }}

    .score-badge {{
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 4px 10px;
      border-radius: 8px;
      font-weight: 700;
      font-size: 0.94rem;
      font-variant-numeric: tabular-nums;
    }}

    .badge-great {{ background: var(--great-bg); color: var(--great-fg); }}
    .badge-good {{ background: var(--good-bg); color: var(--good-fg); }}
    .badge-mid {{ background: var(--mid-bg); color: var(--mid-fg); }}
    .badge-low {{ background: var(--low-bg); color: var(--low-fg); }}
    .badge-muted {{ background: var(--surface-alt); color: var(--muted); border: 1px solid var(--border); }}

    .score-sub {{
      margin-top: 4px;
      font-size: 0.74rem;
      color: var(--muted);
    }}

    .rt-critics {{
      margin-top: 3px;
      font-size: 0.69rem;
      color: var(--muted);
      opacity: 0.82;
    }}

    .col-desc {{
      min-inline-size: 210px;
      max-inline-size: 290px;
    }}

    .desc-text {{
      margin: 0;
      font-size: 0.84rem;
      color: var(--text);
      display: -webkit-box;
      -webkit-line-clamp: 6;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}

    .col-torrents {{
      min-inline-size: 460px;
      padding: 8px 10px;
    }}

    .sub-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.79rem;
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
      background: var(--surface);
    }}

    .sub-table th {{
      font-size: 0.69rem;
      text-transform: uppercase;
      letter-spacing: 0.03em;
      color: var(--muted);
      background: var(--surface-alt);
      padding: 5px 7px;
      text-align: left;
      border-bottom: 1px solid var(--border);
      font-weight: 700;
    }}

    .sub-table td {{
      padding: 6px 7px;
      border-bottom: 1px solid var(--border);
      vertical-align: middle;
    }}

    .sub-table tr:last-child td {{
      border-bottom: 0;
    }}

    .q-wrap {{
      display: flex;
      flex-wrap: wrap;
      gap: 3px;
      align-items: center;
    }}

    .q-badge {{
      display: inline-block;
      padding: 1px 6px;
      border-radius: 4px;
      font-weight: 700;
      font-size: 0.72rem;
    }}
    .res-4k {{ background: #6d28d9; color: #fff; }}
    .res-1080 {{ background: var(--accent); color: #fff; }}
    .res-720 {{ background: var(--mid-bg); color: var(--mid-fg); }}
    .res-sd {{ background: var(--surface-alt); color: var(--muted); border: 1px solid var(--border); }}

    .q-tag {{
      padding: 1px 5px;
      border-radius: 4px;
      border: 1px solid var(--border);
      background: var(--surface-alt);
      font-size: 0.7rem;
      color: var(--text);
    }}
    .q-extra {{
      color: var(--muted);
    }}

    .t-added {{
      margin-top: 2px;
      font-size: 0.68rem;
      color: var(--muted);
    }}

    .st-size {{
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
      font-weight: 600;
    }}

    .st-seed {{
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
      color: var(--seed);
      font-weight: 700;
    }}

    .st-leech {{
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
      color: var(--leech);
      font-weight: 600;
    }}

    .st-links {{
      white-space: nowrap;
    }}

    .dl-group {{
      display: inline-flex;
      gap: 4px;
      align-items: center;
    }}

    .dl-btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      padding: 3px 7px;
      border-radius: 5px;
      border: 1px solid var(--border);
      text-decoration: none;
      font: inherit;
      font-size: 0.73rem;
      font-weight: 600;
      cursor: pointer;
      background: var(--surface-alt);
      color: var(--text);
    }}
    .dl-btn:hover {{
      border-color: var(--accent);
      color: var(--accent);
    }}
    .dl-magnet {{
      background: var(--accent-soft);
      color: var(--accent);
      border-color: transparent;
    }}
    .dl-magnet:hover {{
      filter: brightness(0.95);
    }}
    .dl-watch {{
      background: var(--good-bg);
      color: var(--good-fg);
      border-color: transparent;
    }}
    .dl-watch:hover {{
      filter: brightness(0.95);
      color: var(--good-fg);
      border-color: var(--good-fg);
    }}
    .stream-pill.ready strong {{
      color: var(--seed);
    }}
    .stream-pill.offline strong {{
      color: var(--leech);
    }}

    .empty-state {{
      display: none;
      padding: 36px 20px;
      text-align: center;
      color: var(--muted);
    }}

    .audit-panel {{
      margin-top: 18px;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
    }}

    .audit-panel > summary {{
      padding: 11px 14px;
      cursor: pointer;
      font-size: 0.85rem;
      color: var(--muted);
      background: var(--surface-alt);
    }}
    .audit-panel > summary strong {{
      color: var(--text);
    }}

    .audit-body {{
      max-block-size: 360px;
      overflow: auto;
      padding: 0 14px 12px;
    }}

    .audit-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.8rem;
      margin-top: 8px;
    }}
    .audit-table th,
    .audit-table td {{
      padding: 6px 8px;
      border-bottom: 1px solid var(--border);
      text-align: left;
    }}
    .audit-reason {{
      white-space: nowrap;
      font-weight: 600;
    }}
    .audit-raw-reason {{
      font-weight: 400;
      color: var(--muted);
      font-size: 0.74rem;
    }}

    dialog#media-dialog {{
      padding: 0;
      border: 1px solid var(--border);
      border-radius: 12px;
      background: var(--surface);
      color: var(--text);
      max-inline-size: min(92vw, 1080px);
      max-block-size: 90vh;
      box-shadow: 0 20px 60px rgba(0, 0, 0, 0.45);
    }}
    dialog#media-dialog::backdrop {{
      background: rgba(0, 0, 0, 0.72);
    }}
    .dialog-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 10px 14px;
      border-bottom: 1px solid var(--border);
      gap: 12px;
    }}
    .dialog-head h2 {{
      margin: 0;
      font-size: 1rem;
    }}
    .dialog-body {{
      padding: 12px;
      display: flex;
      justify-content: center;
      align-items: center;
      background: #0b0d11;
    }}
    .dialog-body img {{
      max-inline-size: 100%;
      max-block-size: 76vh;
      border-radius: 6px;
      display: block;
    }}

    /* Responsive stacked cards for narrow containers */
    @container (width < 760px) {{
      table#movies-table {{
        min-inline-size: 0;
      }}
      #movies-table,
      #movies-table > thead,
      #movies-table > tbody,
      #movies-table > tbody > tr,
      #movies-table > tbody > tr > th,
      #movies-table > tbody > tr > td {{
        display: block;
      }}
      #movies-table > thead {{
        display: none;
      }}
      #movies-table > tbody > tr {{
        margin: 12px;
        border: 1px solid var(--border);
        border-radius: 10px;
        overflow: hidden;
      }}
      .col-movie {{
        position: static;
        max-inline-size: none;
      }}
      .col-date::before {{ content: "Дата выхода: "; font-weight: 700; color: var(--muted); }}
      .col-score:nth-of-type(2)::before {{ content: "IMDb: "; font-weight: 700; color: var(--muted); display: block; margin-bottom: 4px; }}
      .col-score:nth-of-type(3)::before {{ content: "Rotten Tomatoes: "; font-weight: 700; color: var(--muted); display: block; margin-bottom: 4px; }}
      .col-desc {{ max-inline-size: none; }}
      .col-torrents {{ min-inline-size: 0; overflow-x: auto; }}
    }}
  </style>
</head>
<body>
  <header class="page-header">
    <div>
      <h1>LimeTorrents — Анализ фильмов</h1>
      <p class="subtitle">Источник: {source_link} · Сформировано: {_esc(generated_at)} · Исключённые страны: {_esc(excluded_countries)}{thresholds_html}</p>
    </div>
    <div class="header-right">
      <span class="stat-pill stream-pill" id="stream-status"><strong>○ Проверка стрим-сервера…</strong></span>
      <span class="stat-pill">Всего торрентов: <strong>{total_scraped}</strong></span>
      <span class="stat-pill">После фильтров: <strong>{kept_torrents}</strong></span>
      <span class="stat-pill">Уникальных фильмов: <strong>{unique_movies}</strong></span>
      <span class="stat-pill">Отброшено: <strong>{excluded_count}</strong></span>
      <button type="button" class="theme-btn" id="theme-toggle" title="Переключить тему">Тема: Авто</button>
    </div>
  </header>

  <section class="controls-bar" aria-label="Фильтры таблицы">
    <div class="controls-card">
      <div class="filter-group filter-search">
        <label for="f-search">Поиск</label>
        <input type="search" id="f-search" placeholder="Название, описание, страна, жанр...">
      </div>
      <div class="filter-group">
        <label for="f-imdb">IMDb от</label>
        <input type="number" id="f-imdb" min="0" max="10" step="0.5" placeholder="любой">
      </div>
      <div class="filter-group">
        <label for="f-rt">RT зрители от (%)</label>
        <input type="number" id="f-rt" min="0" max="100" step="5" placeholder="любой">
      </div>
      <div class="filter-group">
        <label for="f-year">Год от</label>
        <input type="number" id="f-year" min="1920" max="2030" step="1" placeholder="любой">
      </div>
      <div class="filter-group">
        <label for="f-res">Разрешение</label>
        <select id="f-res">
          <option value="all">Все</option>
          <option value="1080">1080p и выше</option>
          <option value="4k">Только 4K (2160p)</option>
        </select>
      </div>
      <button type="button" class="reset-btn" id="f-reset">Сбросить</button>
      <div class="visible-count" id="visible-count">Показано: {unique_movies} из {unique_movies}</div>
    </div>
  </section>

  <main class="main-wrap">
    <div role="status" class="sr-only" id="sort-status"></div>
    <div tabindex="0" role="region" aria-labelledby="movies-caption" class="table-wrapper">
      <table id="movies-table">
        <caption id="movies-caption" class="sr-only">Отфильтрованный список фильмов с рейтингами IMDb, Rotten Tomatoes и вложенными таблицами раздач</caption>
        <thead>
          <tr>
            <th scope="col" data-type="text">
              <button type="button" commandfor="movies-table" command="--sort" aria-description="Sortable">
                <span>Фильм</span><span class="sort-icon" aria-hidden="true"></span>
              </button>
            </th>
            <th scope="col" data-type="text">
              <button type="button" commandfor="movies-table" command="--sort" aria-description="Sortable">
                <span>Дата выхода</span><span class="sort-icon" aria-hidden="true"></span>
              </button>
            </th>
            <th scope="col" data-type="number" aria-sort="descending">
              <button type="button" commandfor="movies-table" command="--sort" aria-description="Sortable">
                <span>IMDb</span><span class="sort-icon" aria-hidden="true"></span>
              </button>
            </th>
            <th scope="col" data-type="number">
              <button type="button" commandfor="movies-table" command="--sort" aria-description="Sortable">
                <span>Rotten Tomatoes</span><span class="sort-icon" aria-hidden="true"></span>
              </button>
            </th>
            <th scope="col">Описание</th>
            <th scope="col" data-type="number">
              <button type="button" commandfor="movies-table" command="--sort" aria-description="Sortable">
                <span>Торренты</span><span class="sort-icon" aria-hidden="true"></span>
              </button>
            </th>
          </tr>
        </thead>
        <tbody>
          {movie_rows_html}
        </tbody>
      </table>
      <div class="empty-state" id="empty-state">Нет фильмов, подходящих под текущие фильтры.</div>
    </div>

    {audit_html}
  </main>

  <dialog id="media-dialog" aria-labelledby="dialog-title">
    <div class="dialog-head">
      <h2 id="dialog-title">Изображение</h2>
      <button type="button" class="reset-btn" id="dialog-close">Закрыть</button>
    </div>
    <div class="dialog-body">
      <img id="dialog-img" src="" alt="">
    </div>
  </dialog>

  <script>
    (() => {{
      const table = document.getElementById('movies-table');
      const tbody = table.tBodies[0];
      const statusEl = document.getElementById('sort-status');
      const collator = new Intl.Collator('ru', {{ numeric: true, sensitivity: 'base' }});
      const canMoveBefore = typeof tbody.moveBefore === 'function';

      function reorderRows(orderedRows) {{
        for (const row of orderedRows) {{
          if (canMoveBefore) {{
            tbody.moveBefore(row, null);
          }} else {{
            tbody.appendChild(row);
          }}
        }}
      }}

      function sortBy(button) {{
        const th = button.closest('th');
        const colIdx = th.cellIndex;
        const type = th.dataset.type || 'text';
        const currentSort = th.getAttribute('aria-sort');
        const direction = currentSort === 'descending' ? 'ascending' : 'descending';

        for (const header of table.tHead.rows[0].cells) {{
          header.removeAttribute('aria-sort');
        }}
        th.setAttribute('aria-sort', direction);

        const factor = direction === 'ascending' ? 1 : -1;
        const rows = [...tbody.rows];
        const keyed = rows.map((row) => {{
          const cell = row.cells[colIdx];
          const raw = cell.dataset.value ?? cell.textContent.trim();
          if (type === 'number') {{
            const missing = raw === '' || Number.isNaN(Number(raw));
            return {{ row, missing, val: missing ? 0 : Number(raw) }};
          }}
          const missing = raw === '';
          return {{ row, missing, val: raw }};
        }});

        keyed.sort((a, b) => {{
          // Always push missing values to the bottom
          if (a.missing !== b.missing) return a.missing ? 1 : -1;
          if (type === 'number') return factor * (a.val - b.val);
          return factor * collator.compare(a.val, b.val);
        }});

        reorderRows(keyed.map((k) => k.row));
        statusEl.textContent = `Отсортировано по «${{button.textContent.trim()}}», ${{direction === 'ascending' ? 'по возрастанию' : 'по убыванию'}}, строк: ${{rows.length}}`;
      }}

      table.addEventListener('command', (event) => {{
        if (event.command === '--sort' && event.source) {{
          sortBy(event.source);
        }}
      }});

      // Fallback only when Invoker Commands are unsupported
      if (!('commandForElement' in HTMLButtonElement.prototype)) {{
        for (const button of table.tHead.querySelectorAll('button[command="--sort"]')) {{
          button.addEventListener('click', () => sortBy(button));
        }}
      }}

      // Filtering
      const fSearch = document.getElementById('f-search');
      const fImdb = document.getElementById('f-imdb');
      const fRt = document.getElementById('f-rt');
      const fYear = document.getElementById('f-year');
      const fRes = document.getElementById('f-res');
      const fReset = document.getElementById('f-reset');
      const visibleCount = document.getElementById('visible-count');
      const emptyState = document.getElementById('empty-state');

      function applyFilters() {{
        const q = fSearch.value.trim().toLowerCase();
        const minImdb = fImdb.value !== '' ? Number(fImdb.value) : null;
        const minRt = fRt.value !== '' ? Number(fRt.value) : null;
        const minYear = fYear.value !== '' ? Number(fYear.value) : null;
        const resFilter = fRes.value;

        const rows = [...tbody.rows];
        let shown = 0;

        for (const row of rows) {{
          let ok = true;
          if (q && !(row.dataset.search || '').includes(q)) ok = false;
          if (ok && minImdb !== null) {{
            const v = row.dataset.imdb !== '' ? Number(row.dataset.imdb) : null;
            if (v === null || v < minImdb) ok = false;
          }}
          if (ok && minRt !== null) {{
            const v = row.dataset.rt !== '' ? Number(row.dataset.rt) : null;
            if (v === null || v < minRt) ok = false;
          }}
          if (ok && minYear !== null) {{
            const v = row.dataset.year !== '' ? Number(row.dataset.year) : null;
            if (v === null || v < minYear) ok = false;
          }}
          if (ok && resFilter === '4k' && row.dataset.has4k !== '1') ok = false;
          if (ok && resFilter === '1080' && row.dataset.has1080 !== '1') ok = false;

          row.hidden = !ok;
          if (ok) shown++;
        }}

        visibleCount.textContent = `Показано: ${{shown}} из ${{rows.length}}`;
        emptyState.style.display = shown === 0 ? 'block' : 'none';
      }}

      [fSearch, fImdb, fRt, fYear, fRes].forEach((el) => el.addEventListener('input', applyFilters));
      fReset.addEventListener('click', () => {{
        fSearch.value = '';
        fImdb.value = '';
        fRt.value = '';
        fYear.value = '';
        fRes.value = 'all';
        applyFilters();
      }});

      // Copy magnet button handler
      tbody.addEventListener('click', async (event) => {{
        const copyBtn = event.target.closest('.dl-copy');
        if (copyBtn) {{
          const mag = copyBtn.dataset.magnet || '';
          try {{
            await navigator.clipboard.writeText(mag);
            const prev = copyBtn.textContent;
            copyBtn.textContent = '✓';
            setTimeout(() => {{ copyBtn.textContent = prev; }}, 1200);
          }} catch {{
            window.prompt('Скопируйте magnet-ссылку:', mag);
          }}
          return;
        }}

        const thumbBtn = event.target.closest('.thumb-btn');
        if (thumbBtn && !thumbBtn.disabled) {{
          const fullImg = thumbBtn.dataset.fullImg || thumbBtn.dataset.poster;
          if (!fullImg) return;
          dialogTitle.textContent = thumbBtn.dataset.title || 'Изображение';
          dialogImg.src = fullImg;
          dialogImg.alt = thumbBtn.dataset.title || '';
          dialog.showModal();
        }}
      }});

      // Lightbox dialog
      const dialog = document.getElementById('media-dialog');
      const dialogTitle = document.getElementById('dialog-title');
      const dialogImg = document.getElementById('dialog-img');
      document.getElementById('dialog-close').addEventListener('click', () => dialog.close());
      dialog.addEventListener('click', (event) => {{
        if (event.target === dialog) dialog.close();
      }});

      // Theme toggle (auto -> dark -> light -> auto)
      const themeBtn = document.getElementById('theme-toggle');
      const modes = ['auto', 'dark', 'light'];
      const labels = {{ auto: 'Тема: Авто', dark: 'Тема: Тёмная', light: 'Тема: Светлая' }};
      let currentTheme = 'auto';
      try {{
        const saved = localStorage.getItem('limetor-theme');
        if (modes.includes(saved)) currentTheme = saved;
      }} catch {{}}

      function applyTheme(mode) {{
        currentTheme = mode;
        if (mode === 'auto') {{
          document.documentElement.removeAttribute('data-theme');
        }} else {{
          document.documentElement.dataset.theme = mode;
        }}
        themeBtn.textContent = labels[mode];
      }}
      applyTheme(currentTheme);
      themeBtn.addEventListener('click', () => {{
        const next = modes[(modes.indexOf(currentTheme) + 1) % modes.length];
        applyTheme(next);
        try {{ localStorage.setItem('limetor-theme', next); }} catch {{}}
      }});

      // Check local streaming preview server health
      const streamStatus = document.getElementById('stream-status');
      const setStreamBadge = (cls, boldText, suffixText = '') => {{
        if (!streamStatus) return;
        streamStatus.className = `stat-pill stream-pill ${{cls}}`;
        const strong = document.createElement('strong');
        strong.textContent = boldText;
        streamStatus.replaceChildren(strong);
        if (suffixText) streamStatus.appendChild(document.createTextNode(suffixText));
      }};
      fetch({repr(f"{stream_base}/api/health")})
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => {{
          if (data && data.ok) {{
            setStreamBadge('ready', '● Стрим-сервер готов');
          }} else {{
            setStreamBadge('offline', '○ Стрим-сервер выключен');
          }}
        }})
        .catch(() => {{
          setStreamBadge('offline', '○ Стрим-сервер выключен', ' (запустите python3 analyze.py)');
        }});
    }})();
  </script>
</body>
</html>
"""
