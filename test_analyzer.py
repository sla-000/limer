import json
from pathlib import Path
import unittest

from metadata import _extract_trailer_url, _score_candidate, is_excluded_country, parse_rt_movie_html, parse_rt_search_html
from report import render_report
from scraper import build_torrent_item, parse_limetorrents_html, parse_release_info, prefilter_torrent

CONFIG = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))


class TestScraperParsing(unittest.TestCase):
    def test_yts_1080p(self):
        info = parse_release_info("The Hunger Games Sunrise On The Reaping (2026) (1080p) [WEBRip] [5 1] [YTS GG - YTS BZ]")
        self.assertEqual(info["clean_title"], "The Hunger Games Sunrise On The Reaping")
        self.assertEqual(info["year"], 2026)
        self.assertEqual(info["resolution"], "1080p")
        self.assertEqual(info["source"], "WEBRip")

    def test_neonoir_x265_10bit(self):
        info = parse_release_info("Ghost Soldier 2026 1080p WEBRip 10Bit DDP5 1 x265-NeoNoir")
        self.assertEqual(info["clean_title"], "Ghost Soldier")
        self.assertEqual(info["year"], 2026)
        self.assertEqual(info["resolution"], "1080p")
        self.assertEqual(info["codec"], "HEVC/x265")
        self.assertIn("10bit", info["audio_hdr"])

    def test_bone_webdl(self):
        info = parse_release_info("WildWood 2026 1080p WEB-DL HEVC x265 5 1 BONE")
        self.assertEqual(info["clean_title"], "WildWood")
        self.assertEqual(info["year"], 2026)
        self.assertEqual(info["source"], "WEB-DL")

    def test_4k_dv_atmos(self):
        info = parse_release_info("The Further Mis-Adventures Of Cliff Booth 2026 2160p NF WEB-DL DDP5 1 Atmos DV H 265-BYNDR")
        self.assertEqual(info["resolution"], "2160p")
        self.assertIn("DV", info["audio_hdr"])
        self.assertIn("Atmos", info["audio_hdr"])
        self.assertGreater(info["quality_rank"], 450)

    def test_truncated_title_recovery_from_torrent_url(self):
        sample_html = """
        <table class="table2">
          <tr><th>Torrent Name</th><th>Added</th><th>Size</th><th>Seed</th><th>Leech</th><th>Health</th></tr>
          <tr>
            <td class="tdleft"><div class="tt-name">
              <a href="http://itorrents.net/torrent/B431A12D1DA61A6841DEE820C776EB98E6E16E99.torrent?title=Dada-(2026)-1080p-Telugu-DVDScr--x264--AAC--2-6GB" class="csprite_dl14"></a>
              <a href="/Dada-torrent-1.html">Dada (2026) 1080p Telugu DVDScr - x264 - A..</a>
            </div></td>
            <td class="tdnormal">2 days ago</td>
            <td class="tdnormal">2.6 GB</td>
            <td class="tdseed">1,234</td>
            <td class="tdleech">567</td>
            <td class="tdright"></td>
          </tr>
        </table>
        """
        rows = parse_limetorrents_html(sample_html)
        self.assertEqual(len(rows), 1)
        self.assertIn("DVDScr", rows[0]["raw_name"])
        self.assertIn("Telugu", rows[0]["raw_name"])
        self.assertEqual(rows[0]["seeders"], 1234)
        self.assertEqual(rows[0]["leechers"], 567)
        self.assertTrue(rows[0]["magnet_url"].startswith("magnet:?xt=urn:btih:B431A12D1DA61A6841DEE820C776EB98E6E16E99"))


class TestPrefilter(unittest.TestCase):
    def _check(self, name: str):
        item = build_torrent_item({"raw_name": name})
        return prefilter_torrent(item, CONFIG)

    def test_excludes_bad_qualities(self):
        self.assertTrue(self._check("Avengers Doomsday 2026 camrip 1080p").startswith("bad_quality:"))
        self.assertTrue(self._check("Avengers Doomsday 2026 1080p V2 CAM x264-DKS").startswith("bad_quality:"))
        self.assertTrue(self._check("Avengers Doomsday (2026) 1080p HDCAMRip - x264").startswith("bad_quality:"))
        self.assertTrue(self._check("Some Movie 2026 1080p HDTS x264").startswith("bad_quality:"))
        self.assertTrue(self._check("Some Movie 2026 1080p Telesync x264").startswith("bad_quality:"))
        self.assertTrue(self._check("Some Movie (2026) 720p DVDScr x264").startswith("bad_quality:"))
        self.assertTrue(self._check("Some Movie (2026) PreDVD 1080p x264").startswith("bad_quality:"))
        self.assertTrue(self._check("Some Movie 2026 Workprint x264").startswith("bad_quality:"))

    def test_excludes_indian_languages_and_abbrevs(self):
        self.assertTrue(self._check("Vrushakarma (2026) 1080p Telugu HQ TRUE WEB-DL").startswith("excluded_language:"))
        self.assertTrue(self._check("O M (2026) 720p Tamil HDRip x264").startswith("excluded_language:"))
        self.assertTrue(self._check("King (2026) 1080p Hindi WEB-DL x264").startswith("excluded_language:"))
        self.assertTrue(self._check("Hail Mary (2026) 720p Malayalam HQ HDRip").startswith("excluded_language:"))
        self.assertTrue(self._check("Haiwaan (2026) 720p HQ HDRip [Tel Tam Hin Mal]").startswith("excluded_language:"))

    def test_excludes_tv_episodes(self):
        self.assertEqual(self._check("Raathiri (2026) 1080p S01 EP01 TRUE WEB-DL"), "tv_episode")
        self.assertEqual(self._check("Show Name 2026 S02E03 1080p WEB-DL"), "tv_episode")

    def test_allows_legitimate_movies(self):
        self.assertIsNone(self._check("Scream (2026) 1080p WEB-DL x264"))
        self.assertIsNone(self._check("Cam (2018) 1080p WEBRip x264"))
        self.assertIsNone(self._check("The Maltese Falcon 1941 1080p BluRay x265"))
        self.assertIsNone(self._check("The Hunger Games Sunrise on the Reaping 2026 2160p MA WEB-DL DDP5 1 Atmos H 265-BYNDR"))


class TestCountryAndRT(unittest.TestCase):
    def test_country_filter_primary_and_any(self):
        cfg_primary = {"excluded_countries": ["India"], "exclude_country_mode": "primary"}
        cfg_any = {"excluded_countries": ["India"], "exclude_country_mode": "any"}
        self.assertEqual(is_excluded_country(["India"], cfg_primary), "India")
        self.assertEqual(is_excluded_country(["India", "United States"], cfg_primary), "India")
        self.assertIsNone(is_excluded_country(["United States", "India"], cfg_primary))
        self.assertEqual(is_excluded_country(["United States", "India"], cfg_any), "India")
        self.assertIsNone(is_excluded_country(["United States", "United Kingdom"], cfg_any))

    def test_candidate_scoring_rejects_spurious_matches(self):
        q = "Ramayana Rise Of A Legend"
        good = _score_candidate(q, 2026, "Ramayana", 2026, "movie")
        bad = _score_candidate(q, 2026, "Tom Holland: Rise of a Superstar", 2026, "movie")
        self.assertGreater(good, 100.0)
        self.assertEqual(bad, -1.0)

    def test_extract_trailer_url(self):
        url, direct = _extract_trailer_url(
            {"trailers": [{"source": "teaser123", "type": "Teaser"}, {"source": "bJQGtSeLPII", "type": "Trailer"}]},
            "Wildwood",
            2026,
        )
        self.assertTrue(direct)
        self.assertEqual(url, "https://www.youtube.com/watch?v=bJQGtSeLPII")

        fb_url, fb_direct = _extract_trailer_url({"trailers": None}, "Some Film", 2026)
        self.assertFalse(fb_direct)
        self.assertIn("youtube.com/results?search_query=Some+Film+2026+official+trailer", fb_url)

    def test_rt_parsers(self):
        search_html = """
        <search-page-media-row release-year="2026" tomatometer-score="52">
          <a href="https://www.rottentomatoes.com/m/digger_2026" data-qa="info-name">Digger</a>
        </search-page-media-row>
        """
        rows = parse_rt_search_html(search_html)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["year"], 2026)
        self.assertEqual(rows[0]["title"], "Digger")

        movie_html = """
        <script id="media-scorecard-json" type="application/json">
          {"audienceScore":{"scorePercent":"88%","bandedRatingCount":"5,000+ Verified Ratings"},"criticsScore":{"scorePercent":"42%","reviewCount":120},"description":"A great plot."}
        </script>
        <script type="application/ld+json">
          {"@type":"Movie","dateCreated":"2026-10-02"}
        </script>
        """
        info = parse_rt_movie_html(movie_html)
        self.assertEqual(info["rt_audience_score"], 88)
        self.assertEqual(info["rt_critics_score"], 42)
        self.assertEqual(info["release_date"], "2026-10-02")


class TestReportGeneration(unittest.TestCase):
    def test_render_report_smoke_and_escaping(self):
        movies = [
            {
                "imdb_id": "tt1234567",
                "imdb_url": "https://www.imdb.com/title/tt1234567/",
                "title": 'Test <script>alert(1)</script> Movie',
                "year": 2026,
                "release_date": "2026-10-02",
                "countries": ["United States"],
                "genres": ["Action"],
                "runtime": "120 min",
                "description": "Hero saves <b>world</b>.",
                "poster": "https://images.metahub.space/poster/small/tt1234567/img",
                "background": "https://images.metahub.space/background/medium/tt1234567/img",
                "trailer_url": "https://www.youtube.com/watch?v=bJQGtSeLPII",
                "trailer_is_direct": True,
                "imdb_rating": 7.8,
                "imdb_votes": 12345,
                "rt_url": "https://www.rottentomatoes.com/m/test",
                "rt_audience_score": 91,
                "rt_audience_count": "5,000+ Verified Ratings",
                "rt_critics_score": 60,
                "torrents": [
                    {
                        "raw_name": "Test Movie 2026 2160p WEB-DL",
                        "resolution": "2160p",
                        "source": "WEB-DL",
                        "codec": "HEVC/x265",
                        "audio_hdr": ["Atmos"],
                        "size_str": "12.5 GB",
                        "seeders": 900,
                        "leechers": 120,
                        "added": "2 days ago",
                        "torrent_url": "http://itorrents.net/torrent/AAA.torrent",
                        "magnet_url": "magnet:?xt=urn:btih:AAA",
                    },
                    {
                        "raw_name": "Test Movie 2026 1080p WEBRip",
                        "resolution": "1080p",
                        "source": "WEBRip",
                        "codec": "x264",
                        "audio_hdr": [],
                        "size_str": "2.1 GB",
                        "seeders": 2400,
                        "leechers": 300,
                        "added": "3 days ago",
                        "torrent_url": "http://itorrents.net/torrent/BBB.torrent",
                        "magnet_url": "magnet:?xt=urn:btih:BBB",
                    },
                ],
            }
        ]
        doc = render_report(
            movies,
            {"total_scraped": 10, "kept_torrents": 2},
            [{"name": "Bad CAM 2026", "reason": "bad_quality:CAM"}],
            "https://www.limetorrents.fun/cat_top/16/Movies/",
            CONFIG,
        )
        self.assertIn('<table class="sub-table">', doc)
        self.assertIn("🍿 91%", doc)
        self.assertIn("(critics: 60%)", doc)
        self.assertIn("2026-10-02", doc)
        self.assertIn("magnet:?xt=urn:btih:AAA", doc)
        self.assertIn("http://itorrents.net/torrent/BBB.torrent", doc)
        self.assertIn("▶ Watch Trailer on YouTube", doc)
        self.assertIn("https://www.youtube.com/watch?v=bJQGtSeLPII", doc)
        self.assertIn("▶ Watch", doc)
        self.assertIn("http://127.0.0.1:8787/watch?magnet=magnet", doc)
        self.assertIn("stream-status", doc)
        self.assertIn("IMDb ≥ 6.0", doc)
        self.assertIn("RT Audience ≥ 75%", doc)
        self.assertNotIn("<script>alert(1)</script>", doc)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", doc)
        self.assertIn('aria-sort="descending"', doc)

    def test_config_rating_thresholds(self):
        self.assertEqual(CONFIG.get("min_imdb_rating"), 6.0)
        self.assertEqual(CONFIG.get("min_rt_audience"), 75)


if __name__ == "__main__":
    unittest.main()
