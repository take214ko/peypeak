import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from pointget import collector, data_store, db_manager, gemini_extractor, normalizer, rss_fetcher


class TestNormalizer(unittest.TestCase):
    def test_normalize_site_name(self):
        self.assertEqual(normalizer.normalize_site_name("MOPPY"), "モッピー")
        self.assertEqual(normalizer.normalize_site_name("moppy"), "モッピー")
        self.assertEqual(normalizer.normalize_site_name("ﾓｯﾋﾟｰ"), "モッピー")
        self.assertEqual(normalizer.normalize_site_name("hapitas"), "ハピタス")
        self.assertEqual(normalizer.normalize_site_name("point income"), "ポイントインカム")
        self.assertEqual(normalizer.normalize_site_name("ポイカム"), "ポイントインカム")
        self.assertEqual(normalizer.normalize_site_name("a8.net"), "A8ネット")
        self.assertEqual(normalizer.normalize_site_name("ライフメディア"), "ニフティポイントクラブ")
        self.assertEqual(normalizer.normalize_site_name("ポール"), "Powl")
        self.assertIsNone(normalizer.normalize_site_name("未知のポイントサイト"))
        self.assertIsNone(normalizer.normalize_site_name(None))

    def test_normalize_project_name_aliases_and_brackets(self):
        self.assertEqual(normalizer.normalize_project_name("OLEIVE"), "Olive")
        self.assertEqual(normalizer.normalize_project_name("olive"), "Olive")
        self.assertEqual(normalizer.normalize_project_name("オリーブ"), "Olive")
        self.assertEqual(normalizer.normalize_project_name("JCBcardw"), "JCB CARD W")
        self.assertEqual(normalizer.normalize_project_name("UNEXT"), "U-NEXT")
        self.assertEqual(normalizer.normalize_project_name("UFJ銀行"), "三菱UFJ銀行")
        self.assertEqual(normalizer.normalize_project_name("【楽天カード】"), "楽天カード")
        self.assertEqual(normalizer.normalize_project_name("「SBI証券」"), "SBI証券")
        self.assertEqual(normalizer.normalize_project_name("<b>楽天銀行</b>"), "楽天銀行")

    def test_normalize_project_name_rejects_invalid(self):
        self.assertIsNone(normalizer.normalize_project_name(""))
        self.assertIsNone(normalizer.normalize_project_name("紹介キャンペーン"))
        self.assertIsNone(normalizer.normalize_project_name("新規入会"))
        self.assertIsNone(normalizer.normalize_project_name("モッピー"))
        self.assertIsNone(normalizer.normalize_project_name("MOPPY"))
        self.assertIsNone(normalizer.normalize_project_name("あ" * 81))

    def test_normalize_points(self):
        self.assertEqual(normalizer.normalize_points(12000), 12000)
        self.assertEqual(normalizer.normalize_points(12000.0), 12000)
        self.assertEqual(normalizer.normalize_points("12,000pt"), 12000)
        self.assertEqual(normalizer.normalize_points("8,500円"), 8500)
        self.assertEqual(normalizer.normalize_points("10000ポイント"), 10000)
        self.assertIsNone(normalizer.normalize_points(True))
        self.assertIsNone(normalizer.normalize_points(12.5))
        self.assertIsNone(normalizer.normalize_points(0))
        self.assertIsNone(normalizer.normalize_points(1_000_001))
        self.assertIsNone(normalizer.normalize_points("abc"))

    def test_custom_aliases_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            aliases_path = os.path.join(tmpdir, "aliases.json")
            with open(aliases_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "site_aliases": {"もっぴ": "モッピー"},
                        "project_aliases": {"テスト案件旧名": "テスト案件新名"},
                    },
                    f,
                    ensure_ascii=False,
                )
            self.assertEqual(
                normalizer.normalize_site_name("もっぴ", aliases_path=aliases_path),
                "モッピー",
            )
            self.assertEqual(
                normalizer.normalize_project_name("テスト案件旧名", aliases_path=aliases_path),
                "テスト案件新名",
            )


class TestDataStore(unittest.TestCase):
    def test_load_normalize_and_deduplicate(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "data.json")
            raw = [
                {
                    "site_name": "MOPPY",
                    "project_name": "olive",
                    "highest_points": 10000,
                    "updated_at": "2026-06-19 08:00:00",
                },
                {
                    "site_name": "モッピー",
                    "project_name": "OLEIVE",
                    "highest_points": 12000,
                    "updated_at": "2026-06-19 09:00:00",
                },
                {
                    "site_name": "ハピタス",
                    "project_name": "UFJ銀行",
                    "highest_points": 12000,
                    "updated_at": "2026-07-23 14:07:38",
                },
            ]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False)

            records, modified = data_store.load_and_normalize_data(path)
            self.assertTrue(modified)
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0]["project_name"], "三菱UFJ銀行")
            self.assertEqual(records[1]["site_name"], "モッピー")
            self.assertEqual(records[1]["project_name"], "Olive")
            self.assertEqual(records[1]["highest_points"], 12000)

    def test_merge_candidates_updates_only_on_new_high(self):
        existing = [
            {
                "site_name": "モッピー",
                "project_name": "楽天カード",
                "highest_points": 15000,
                "updated_at": "2026-06-19 07:46:36",
            },
            {
                "site_name": "ハピタス",
                "project_name": "Olive",
                "highest_points": 12000,
                "updated_at": "2026-07-23 14:11:39",
            },
        ]
        candidates = [
            # 同値 -> updated_at維持
            {"site_name": "MOPPY", "project_name": "楽天カード", "points": 15000},
            # 下回る -> updated_at維持
            {"site_name": "ハピタス", "project_name": "olive", "points": 9000},
            # 最高値更新 -> updated_at更新
            {"site_name": "ハピタス", "project_name": "オリーブ", "points": 16000},
            # 新規追加
            {"site_name": "モッピー", "project_name": "SBI証券", "points": 18000},
            # 異常値（範囲外） -> スキップ
            {"site_name": "モッピー", "project_name": "楽天銀行", "points": 50},
        ]
        result = data_store.merge_candidates(
            existing,
            candidates,
            now_str="2026-12-31 12:00:00",
            min_points=100,
            max_points=500_000,
        )
        self.assertTrue(result["changed"])
        self.assertEqual(len(result["added"]), 1)
        self.assertEqual(len(result["updated"]), 1)
        self.assertEqual(result["unchanged"], 2)
        self.assertEqual(result["skipped"], 1)

        by_key = {(r["site_name"], r["project_name"]): r for r in result["records"]}
        self.assertEqual(by_key[("モッピー", "楽天カード")]["highest_points"], 15000)
        self.assertEqual(by_key[("モッピー", "楽天カード")]["updated_at"], "2026-06-19 07:46:36")
        self.assertEqual(by_key[("ハピタス", "Olive")]["highest_points"], 16000)
        self.assertEqual(by_key[("ハピタス", "Olive")]["updated_at"], "2026-12-31 12:00:00")
        self.assertEqual(by_key[("モッピー", "SBI証券")]["highest_points"], 18000)

    def test_save_data_atomic_and_deterministic_sort(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "data.json")
            records = [
                {"site_name": "モッピー", "project_name": "B案件", "highest_points": 5000, "updated_at": "2026-01-01 00:00:00"},
                {"site_name": "ハピタス", "project_name": "A案件", "highest_points": 8000, "updated_at": "2026-01-01 00:00:00"},
                {"site_name": "モッピー", "project_name": "C案件", "highest_points": 1000, "updated_at": "2026-02-01 00:00:00"},
            ]
            data_store.save_data(records, path)
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            self.assertEqual([r["project_name"] for r in loaded], ["C案件", "A案件", "B案件"])


class TestRssFetcher(unittest.TestCase):
    def test_parse_rss2_with_bom_and_html(self):
        xml = (
            "\ufeff<?xml version='1.0' encoding='UTF-8'?>"
            "<rss version='2.0' xmlns:content='http://purl.org/rss/1.0/modules/content/'>"
            "<channel><title>Test</title>"
            "<item>"
            "<guid>guid-1</guid>"
            "<title>【速報】モッピーで楽天カードが15,000pt</title>"
            "<link>https://example.com/1</link>"
            "<description><![CDATA[<script>alert(1)</script><p>今だけ<b>15,000pt</b></p>]]></description>"
            "<pubDate>Wed, 30 Dec 2026 09:00:00 +0900</pubDate>"
            "</item>"
            "</channel></rss>"
        ).encode("utf-8")
        entries = rss_fetcher.parse_feed_xml(xml, feed_name="test-rss2")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].entry_id, "guid-1")
        self.assertNotIn("alert(1)", entries[0].summary)
        self.assertIn("15,000pt", entries[0].summary)
        self.assertIsNotNone(entries[0].published_at)

    def test_parse_atom(self):
        xml = """<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Atom Feed</title>
          <entry>
            <id>tag:example.com,2026:1</id>
            <title>ハピタスでSBI証券が20,000円相当</title>
            <link rel="self" href="https://example.com/self"/>
            <link rel="alternate" href="https://example.com/post/1"/>
            <updated>2026-12-30T10:00:00Z</updated>
            <summary type="html">&lt;p&gt;過去最高更新 20,000pt&lt;/p&gt;</summary>
          </entry>
        </feed>
        """.encode("utf-8")
        entries = rss_fetcher.parse_feed_xml(xml, feed_name="test-atom")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].link, "https://example.com/post/1")
        self.assertEqual(entries[0].summary, "過去最高更新 20,000pt")

    def test_parse_rss1_rdf(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rdf:RDF
          xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
          xmlns="http://purl.org/rss/1.0/"
          xmlns:dc="http://purl.org/dc/elements/1.1/">
          <item rdf:about="https://example.com/rdf/1">
            <title>ちょびリッチで24,000pt</title>
            <link>https://example.com/rdf/1</link>
            <description>12,000円相当にアップ</description>
            <dc:date>2026-12-29T12:00:00+09:00</dc:date>
          </item>
        </rdf:RDF>
        """.encode("utf-8")
        entries = rss_fetcher.parse_feed_xml(xml, feed_name="test-rdf")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].entry_id, "https://example.com/rdf/1")
        self.assertIn("12,000円相当", entries[0].summary)

    def test_fetch_feed_max_age_filter(self):
        now = datetime(2026, 12, 31, 0, 0, 0, tzinfo=timezone.utc)
        recent = (now - timedelta(days=2)).strftime("%a, %d %b %Y %H:%M:%S +0000")
        old = (now - timedelta(days=30)).strftime("%a, %d %b %Y %H:%M:%S +0000")
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>AgeTest</title>
          <item><guid>new-1</guid><title>モッピー 1000pt</title><pubDate>{recent}</pubDate></item>
          <item><guid>old-1</guid><title>モッピー 2000pt</title><pubDate>{old}</pubDate></item>
        </channel></rss>""".encode("utf-8")

        fake_resp = mock.Mock(status_code=200, content=xml)
        fake_session = mock.Mock()
        fake_session.get.return_value = fake_resp

        entries = rss_fetcher.fetch_feed(
            {"name": "age", "url": "https://example.com/rss"},
            max_age_days=14,
            session=fake_session,
            now_utc=now,
        )
        self.assertEqual([e.entry_id for e in entries], ["new-1"])

    def test_is_relevant_entry(self):
        yes_entry = rss_fetcher.FeedEntry("1", "f", "モッピーで楽天カード 12,000pt", "", "", None)
        no_amount = rss_fetcher.FeedEntry("2", "f", "モッピーの還元率が2%に上昇", "", "", None)
        no_site = rss_fetcher.FeedEntry("3", "f", "ランチが1,000円だった話", "", "", None)
        hint_entry = rss_fetcher.FeedEntry("4", "f", "SBI証券が18,000円相当にアップ", "", "", None, default_site="ハピタス")

        self.assertTrue(rss_fetcher.is_relevant_entry(yes_entry))
        self.assertFalse(rss_fetcher.is_relevant_entry(no_amount))
        self.assertFalse(rss_fetcher.is_relevant_entry(no_site))
        self.assertTrue(rss_fetcher.is_relevant_entry(hint_entry))


class TestGeminiExtractor(unittest.TestCase):
    def test_parse_response_formats(self):
        deals_obj = gemini_extractor.parse_gemini_response_text(
            '{"deals": [{"site_name": "モッピー", "project_name": "楽天カード", "points": 15000}]}'
        )
        deals_list = gemini_extractor.parse_gemini_response_text(
            '[{"site_name": "ハピタス", "project_name": "Olive", "points": 12000}]'
        )
        deals_single = gemini_extractor.parse_gemini_response_text(
            '{"site_name": "モッピー", "project_name": "SBI証券", "points": 20000}'
        )
        self.assertEqual(len(deals_obj), 1)
        self.assertEqual(len(deals_list), 1)
        self.assertEqual(len(deals_single), 1)

    def test_prompt_contains_rules_and_known_projects(self):
        prompt = gemini_extractor.build_extraction_prompt("記事本文", known_projects=["Olive", "楽天証券"])
        self.assertIn("Olive", prompt)
        self.assertIn("10pt = 1円", prompt)
        self.assertIn("ちょびリッチ: 2pt = 1円", prompt)
        self.assertIn("ポイントインカム", prompt)

    def test_get_gemini_model_empty_env_fallback(self):
        with mock.patch.dict(os.environ, {"GEMINI_MODEL": ""}):
            self.assertEqual(gemini_extractor.get_gemini_model(), gemini_extractor.DEFAULT_GEMINI_MODEL)
        with mock.patch.dict(os.environ, {"GEMINI_MODEL": "gemini-3.5-flash"}):
            self.assertEqual(gemini_extractor.get_gemini_model(), "gemini-3.5-flash")

    def test_extract_deals_retries_on_503_and_429(self):
        entry = rss_fetcher.FeedEntry("1", "f", "モッピー 楽天カード 16,000pt", "", "", None)
        fake_client = mock.Mock()
        fake_ok = mock.Mock(
            text='{"deals": [{"site_name": "モッピー", "project_name": "楽天カード", "points": 16000}]}'
        )
        fake_client.models.generate_content.side_effect = [
            RuntimeError("503 UNAVAILABLE"),
            RuntimeError("429 RESOURCE_EXHAUSTED"),
            fake_ok,
        ]
        waits: list[float] = []
        result = gemini_extractor.extract_deals_from_entries(
            [entry],
            client=fake_client,
            sleep_fn=waits.append,
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["points"], 16000)
        self.assertEqual(waits, [1, 6])


class TestCollectorE2E(unittest.TestCase):
    def _write_feeds(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "settings": {
                        "max_items_per_feed": 10,
                        "max_age_days": 14,
                        "max_entries_per_run": 10,
                        "batch_size": 2,
                        "request_timeout_seconds": 5,
                        "feed_delay_seconds": 0,
                        "api_delay_seconds": 0,
                        "min_points": 100,
                        "max_points": 500000,
                    },
                    "feeds": [
                        {"name": "mock-feed", "url": "https://example.com/rss", "enabled": True}
                    ],
                },
                f,
                ensure_ascii=False,
            )

    def test_first_run_updates_second_run_skips(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            feeds_path = os.path.join(tmpdir, "feeds.json")
            data_path = os.path.join(tmpdir, "data.json")
            state_path = os.path.join(tmpdir, "processed.json")
            self._write_feeds(feeds_path)
            data_store.save_data(
                [
                    {
                        "site_name": "モッピー",
                        "project_name": "楽天カード",
                        "highest_points": 15000,
                        "updated_at": "2026-06-19 07:46:36",
                    }
                ],
                data_path,
            )

            sample_entries = [
                rss_fetcher.FeedEntry("id-1", "mock-feed", "モッピー 楽天カード 18,000pt", "", "", None),
                rss_fetcher.FeedEntry("id-2", "mock-feed", "関係ないニュース", "", "", None),
            ]
            extract_calls = {"count": 0}

            def fake_extract(batch, **kwargs):
                extract_calls["count"] += 1
                return [{"site_name": "MOPPY", "project_name": "楽天カード", "points": 18000}]

            res1 = collector.run_collection(
                feeds_path=feeds_path,
                data_path=data_path,
                state_path=state_path,
                api_key="dummy-key",
                now_str="2026-12-31 19:00:00",
                fetch_fn=lambda *a, **kw: sample_entries,
                extract_fn=fake_extract,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(res1["exit_code"], 0)
            self.assertEqual(extract_calls["count"], 1)
            self.assertEqual(len(res1["updated"]), 1)
            self.assertTrue(res1["data_saved"])

            res2 = collector.run_collection(
                feeds_path=feeds_path,
                data_path=data_path,
                state_path=state_path,
                api_key="dummy-key",
                now_str="2026-12-31 20:00:00",
                fetch_fn=lambda *a, **kw: sample_entries,
                extract_fn=fake_extract,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(res2["exit_code"], 0)
            self.assertEqual(extract_calls["count"], 1)
            self.assertFalse(res2["data_saved"])

    def test_dry_run_does_not_write_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            feeds_path = os.path.join(tmpdir, "feeds.json")
            data_path = os.path.join(tmpdir, "data.json")
            state_path = os.path.join(tmpdir, "processed.json")
            self._write_feeds(feeds_path)
            data_store.save_data([], data_path)

            sample_entries = [
                rss_fetcher.FeedEntry("id-dry", "mock-feed", "ハピタス SBI証券 20,000pt", "", "", None)
            ]
            res = collector.run_collection(
                feeds_path=feeds_path,
                data_path=data_path,
                state_path=state_path,
                dry_run=True,
                api_key="dummy-key",
                fetch_fn=lambda *a, **kw: sample_entries,
                extract_fn=lambda batch, **kw: [{"site_name": "ハピタス", "project_name": "SBI証券", "points": 20000}],
                sleep_fn=lambda _: None,
            )
            self.assertEqual(res["exit_code"], 0)
            self.assertEqual(len(res["added"]), 1)
            self.assertFalse(res["data_saved"])
            self.assertFalse(os.path.exists(state_path))
            with open(data_path, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f), [])

    def test_failed_batch_remains_unprocessed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            feeds_path = os.path.join(tmpdir, "feeds.json")
            data_path = os.path.join(tmpdir, "data.json")
            state_path = os.path.join(tmpdir, "processed.json")
            self._write_feeds(feeds_path)
            data_store.save_data([], data_path)

            sample_entries = [
                rss_fetcher.FeedEntry("id-fail", "mock-feed", "モッピー Olive 14,000pt", "", "", None)
            ]

            def failing_extract(batch, **kwargs):
                raise RuntimeError("API failure")

            res = collector.run_collection(
                feeds_path=feeds_path,
                data_path=data_path,
                state_path=state_path,
                api_key="dummy-key",
                fetch_fn=lambda *a, **kw: sample_entries,
                extract_fn=failing_extract,
                sleep_fn=lambda _: None,
            )
            self.assertEqual(res["exit_code"], 0)
            self.assertEqual(res["failed_batches"], 1)
            self.assertEqual(res["processed_entries"], 0)
            self.assertFalse(os.path.exists(state_path))


class TestDbManager(unittest.TestCase):
    def test_upsert_preserves_updated_at_when_not_higher(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test.db")
            db_manager.init_db(db_name=db_path)

            updated, old_pts = db_manager.upsert_project("モッピー", "楽天カード", 15000, db_name=db_path)
            self.assertTrue(updated)
            self.assertEqual(old_pts, 0)

            conn = sqlite3.connect(db_path)
            conn.execute(
                "UPDATE projects SET updated_at = ? WHERE site_name = ? AND project_name = ?",
                ("2026-01-01 00:00:00", "モッピー", "楽天カード"),
            )
            conn.commit()
            conn.close()

            updated2, old_pts2 = db_manager.upsert_project("モッピー", "楽天カード", 12000, db_name=db_path)
            self.assertFalse(updated2)
            self.assertEqual(old_pts2, 15000)

            conn = sqlite3.connect(db_path)
            row = conn.execute(
                "SELECT highest_points, updated_at FROM projects WHERE site_name = ? AND project_name = ?",
                ("モッピー", "楽天カード"),
            ).fetchone()
            conn.close()
            self.assertEqual(row[0], 15000)
            self.assertEqual(row[1], "2026-01-01 00:00:00")


if __name__ == "__main__":
    unittest.main()
