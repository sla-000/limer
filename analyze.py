#!/usr/bin/env python3
"""Analyze LimeTorrents Top Movies, fetch IMDb & Rotten Tomatoes ratings, and build report.html."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser

from metadata import (
    MetadataCache,
    enrich_candidates,
    is_excluded_country,
    load_imdb_ratings,
    normalize_title,
)
from report import render_report
from scraper import TorrentItem, build_torrent_item, fetch_limetorrents, prefilter_torrent

BASE_DIR = Path(__file__).resolve().parent


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _initial_group_key(item: TorrentItem) -> str:
    return f"{normalize_title(item.clean_title)}|{item.year or ''}"


def _merge_metadata(existing: dict, candidate: dict) -> dict:
    """Prefer richer metadata record when merging duplicate title groups."""
    merged = dict(existing)
    for field in (
        "imdb_id",
        "imdb_url",
        "title",
        "year",
        "release_date",
        "runtime",
        "description",
        "poster",
        "background",
        "rt_url",
        "rt_audience_count",
        "rt_audience_sentiment",
        "rt_critics_sentiment",
    ):
        if not merged.get(field) and candidate.get(field):
            merged[field] = candidate[field]
    if merged.get("imdb_rating") is None and candidate.get("imdb_rating") is not None:
        merged["imdb_rating"] = candidate["imdb_rating"]
    if merged.get("imdb_votes") is None and candidate.get("imdb_votes") is not None:
        merged["imdb_votes"] = candidate["imdb_votes"]
    if merged.get("rt_audience_score") is None and candidate.get("rt_audience_score") is not None:
        merged["rt_audience_score"] = candidate["rt_audience_score"]
    if merged.get("rt_critics_score") is None and candidate.get("rt_critics_score") is not None:
        merged["rt_critics_score"] = candidate["rt_critics_score"]
    if not merged.get("countries") and candidate.get("countries"):
        merged["countries"] = candidate["countries"]
    if not merged.get("genres") and candidate.get("genres"):
        merged["genres"] = candidate["genres"]
    if candidate.get("trailer_is_direct") and not merged.get("trailer_is_direct"):
        merged["trailer_url"] = candidate.get("trailer_url") or ""
        merged["trailer_is_direct"] = True
    elif not merged.get("trailer_url") and candidate.get("trailer_url"):
        merged["trailer_url"] = candidate["trailer_url"]
        merged["trailer_is_direct"] = bool(candidate.get("trailer_is_direct"))
    return merged


def _stream_endpoint(config: dict) -> tuple[str, int, str]:
    scfg = config.get("stream_server") or {}
    host = str(scfg.get("host") or "127.0.0.1")
    port = int(scfg.get("port") or 8787)
    return host, port, f"http://{host}:{port}"


def check_stream_health(base_url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/api/health", timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok"))
    except Exception:
        return False


def stop_existing_stream_server(config: dict, server_script: Path) -> None:
    """Stop any previously running stream server instance on the configured endpoint."""
    _, _, base_url = _stream_endpoint(config)
    if not check_stream_health(base_url, timeout=0.6):
        return

    try:
        req = urllib.request.Request(f"{base_url}/api/shutdown", method="POST")
        with urllib.request.urlopen(req, timeout=1.5):
            pass
    except Exception:
        pass

    for _ in range(10):
        if not check_stream_health(base_url, timeout=0.3):
            return
        time.sleep(0.2)

    try:
        subprocess.run(
            ["pkill", "-f", str(server_script)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        pass

    for _ in range(10):
        if not check_stream_health(base_url, timeout=0.3):
            return
        time.sleep(0.2)


def start_stream_server_foreground(config: dict) -> subprocess.Popen | None:
    """Start local Node.js BitTorrent streaming server as a foreground child process."""
    host, port, base_url = _stream_endpoint(config)
    scfg = config.get("stream_server") or {}
    if not scfg.get("auto_start", True):
        return None

    server_script = BASE_DIR / "server" / "index.mjs"
    webtorrent_dir = BASE_DIR / "server" / "node_modules" / "webtorrent"
    node_bin = shutil.which("node")
    if not node_bin or not server_script.exists() or not webtorrent_dir.exists():
        print(
            "      Стрим-сервер предпросмотра не установлен (выполните: cd server && npm install --omit=optional)",
            file=sys.stderr,
        )
        return None

    stop_existing_stream_server(config, server_script)

    log_path = BASE_DIR / ".cache" / "stream-server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = log_path.open("a", encoding="utf-8")
    env = os.environ.copy()
    env["HOST"] = host
    env["PORT"] = str(port)
    try:
        proc = subprocess.Popen(
            [node_bin, str(server_script)],
            cwd=str(server_script.parent),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            env=env,
        )
    except Exception as exc:
        print(f"      Не удалось запустить стрим-сервер: {exc}", file=sys.stderr)
        return None
    finally:
        log_file.close()

    for _ in range(25):
        if proc.poll() is not None:
            return None
        if check_stream_health(base_url, timeout=0.5):
            return proc
        time.sleep(0.2)

    if proc.poll() is None:
        proc.terminate()
    return None


def run(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    config_path = Path(args.config).expanduser().resolve()
    config = load_config(config_path)

    url = args.url or config["url"]
    output_path = Path(args.output or config.get("output_html", "report.html"))
    if not output_path.is_absolute():
        output_path = BASE_DIR / output_path

    cache_dir = BASE_DIR / ".cache"
    ttl_hours = float(config.get("cache_ttl_hours", 24))
    max_workers = int(config.get("max_workers", 6))

    print(f"[1/5] Загрузка списка торрентов: {url}")
    raw_rows = fetch_limetorrents(url)
    print(f"      Найдено строк: {len(raw_rows)}")

    excluded_items: list[dict[str, str]] = []
    kept_items: list[TorrentItem] = []

    for raw in raw_rows:
        item = build_torrent_item(raw)
        reason = prefilter_torrent(item, config)
        if reason:
            excluded_items.append({"name": item.raw_name, "reason": reason})
        else:
            kept_items.append(item)

    print(
        f"[2/5] Предфильтр (CAM/TS/SCR, языки, сериалы): оставлено {len(kept_items)}, "
        f"отброшено {len(excluded_items)}"
    )

    groups: dict[str, list[TorrentItem]] = defaultdict(list)
    group_queries: dict[str, tuple[str, int | None]] = {}
    for item in kept_items:
        gk = _initial_group_key(item)
        groups[gk].append(item)
        if gk not in group_queries:
            group_queries[gk] = (item.clean_title, item.year)

    candidates = [(gk, title, year) for gk, (title, year) in group_queries.items()]
    print(f"[3/5] Поиск метаданных (IMDb, Cinemeta, Rotten Tomatoes) для {len(candidates)} уникальных названий...")
    cache = MetadataCache(cache_dir / "metadata_cache.json", ttl_hours=ttl_hours, refresh=args.refresh_cache)
    enriched = enrich_candidates(candidates, cache, max_workers=max_workers)

    imdb_ids = {m.get("imdb_id", "") for m in enriched.values() if m.get("imdb_id")}
    print(f"[4/5] Загрузка свежих рейтингов IMDb (title.ratings.tsv.gz) для {len(imdb_ids)} фильмов...")
    ratings_map: dict[str, tuple[float, int]] = {}
    try:
        ratings_map = load_imdb_ratings(imdb_ids, cache_dir, ttl_hours=ttl_hours, refresh=args.refresh_cache)
    except Exception as exc:
        print(f"      Предупреждение: не удалось загрузить IMDb dataset ({exc}); используется Cinemeta.", file=sys.stderr)

    for meta in enriched.values():
        tid = meta.get("imdb_id")
        if tid and tid in ratings_map:
            meta["imdb_rating"], meta["imdb_votes"] = ratings_map[tid]

    # Merge groups resolving to the same IMDb ID or same normalized official title + year
    merged_groups: dict[str, dict] = {}
    for gk, items in groups.items():
        meta = enriched.get(gk, {"title": group_queries[gk][0], "year": group_queries[gk][1]})
        tid = meta.get("imdb_id")
        if tid:
            merge_key = f"imdb:{tid}"
        else:
            merge_key = f"title:{normalize_title(meta.get('title') or group_queries[gk][0])}|{meta.get('year') or group_queries[gk][1] or ''}"

        if merge_key not in merged_groups:
            merged_groups[merge_key] = {"meta": dict(meta), "torrents": []}
        else:
            merged_groups[merge_key]["meta"] = _merge_metadata(merged_groups[merge_key]["meta"], meta)
        merged_groups[merge_key]["torrents"].extend(items)

    # Apply post-enrichment filters & deduplicate infohashes
    min_year = config.get("min_year")
    min_imdb = config.get("min_imdb_rating")
    min_rt = config.get("min_rt_audience")

    final_movies: list[dict] = []
    for entry in merged_groups.values():
        meta = entry["meta"]
        torrents: list[TorrentItem] = entry["torrents"]

        # Deduplicate by infohash (keep higher seeders)
        by_hash: dict[str, TorrentItem] = {}
        no_hash: list[TorrentItem] = []
        for t in torrents:
            if t.infohash:
                if t.infohash not in by_hash or t.seeders > by_hash[t.infohash].seeders:
                    by_hash[t.infohash] = t
            else:
                no_hash.append(t)
        unique_torrents = list(by_hash.values()) + no_hash
        unique_torrents.sort(key=lambda t: (t.quality_rank, t.seeders, t.size_bytes), reverse=True)

        bad_country = is_excluded_country(meta.get("countries") or [], config)
        if bad_country:
            for t in unique_torrents:
                excluded_items.append({"name": t.raw_name, "reason": f"excluded_country:{bad_country}"})
            continue

        if min_year is not None and meta.get("year") and int(meta["year"]) < int(min_year):
            for t in unique_torrents:
                excluded_items.append({"name": t.raw_name, "reason": f"min_year:{min_year}"})
            continue

        if min_imdb is not None:
            r = meta.get("imdb_rating")
            if r is None or float(r) < float(min_imdb):
                detail = "none" if r is None else f"{float(r):.1f}<{min_imdb}"
                for t in unique_torrents:
                    excluded_items.append({"name": t.raw_name, "reason": f"min_imdb_rating:{detail}"})
                continue

        if min_rt is not None:
            s = meta.get("rt_audience_score")
            if s is None or int(s) < int(min_rt):
                detail = "none" if s is None else f"{int(s)}%<{min_rt}%"
                for t in unique_torrents:
                    excluded_items.append({"name": t.raw_name, "reason": f"min_rt_audience:{detail}"})
                continue

        movie_record = dict(meta)
        movie_record["torrents"] = [asdict(t) for t in unique_torrents]
        final_movies.append(movie_record)

    kept_final_torrents = sum(len(m["torrents"]) for m in final_movies)
    stats = {
        "total_scraped": len(raw_rows),
        "kept_torrents": kept_final_torrents,
        "unique_movies": len(final_movies),
        "excluded_count": len(excluded_items),
    }

    print(f"[5/5] Генерация HTML-отчёта: {output_path}")
    html_doc = render_report(final_movies, stats, excluded_items, url, config)
    output_path.write_text(html_doc, encoding="utf-8")

    elapsed = time.perf_counter() - t0
    reason_counts = Counter(item["reason"].split(":", 1)[0] for item in excluded_items)
    imdb_matched = sum(1 for m in final_movies if m.get("imdb_id"))
    imdb_rated = sum(1 for m in final_movies if m.get("imdb_rating") is not None)
    rt_matched = sum(1 for m in final_movies if m.get("rt_audience_score") is not None)

    print(
        f"\nГотово за {elapsed:.1f} с!\n"
        f"  Торрентов собрано:     {len(raw_rows)}\n"
        f"  Уникальных фильмов:    {len(final_movies)} (раздач: {kept_final_torrents})\n"
        f"  Найдено на IMDb:       {imdb_matched}/{len(final_movies)} (с оценкой: {imdb_rated})\n"
        f"  Оценка зрителей RT:    {rt_matched}/{len(final_movies)}\n"
        f"  Отброшено всего:       {len(excluded_items)} {dict(reason_counts)}\n"
        f"  Отчёт:                 {output_path}"
    )

    server_proc: subprocess.Popen | None = None
    _, _, base_url = _stream_endpoint(config)
    if not args.no_serve:
        server_proc = start_stream_server_foreground(config)
        if server_proc is not None:
            print(f"  Стрим-сервер:          готов ({base_url})")

    should_open = (not args.no_open) and bool(config.get("open_browser", True))
    if should_open:
        if server_proc is not None:
            webbrowser.open(f"{base_url}/")
        else:
            webbrowser.open(output_path.resolve().as_uri())

    if server_proc is not None:
        print(
            f"\nСтрим-сервер запущен: {base_url}/\n"
            "Нажмите Ctrl+C, чтобы остановить сервер и вернуться в консоль…",
            flush=True,
        )
        try:
            server_proc.wait()
        except KeyboardInterrupt:
            print("\nОстановка стрим-сервера…", flush=True)
            if server_proc.poll() is None:
                server_proc.terminate()
                try:
                    server_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server_proc.kill()
                    server_proc.wait(timeout=2)
            print("Стрим-сервер остановлен.")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="LimeTorrents movie analyzer (local HTML report)")
    parser.add_argument("--config", default=str(BASE_DIR / "config.json"), help="Path to config.json")
    parser.add_argument("--url", default=None, help="Override LimeTorrents URL")
    parser.add_argument("--output", default=None, help="Override output HTML path")
    parser.add_argument("--no-open", action="store_true", help="Do not open report.html in browser")
    parser.add_argument("--no-serve", action="store_true", help="Do not auto-start local streaming server")
    parser.add_argument("--refresh-cache", action="store_true", help="Refresh cached ratings and metadata")
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
