import json
import os
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import build_site
import deploy_r2


def _create_sample_db(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE makers (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          slug TEXT NOT NULL UNIQUE,
          name_ja TEXT NOT NULL
        );
        CREATE TABLE models (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name_ja TEXT NOT NULL,
          image_r2_key TEXT
        );
        CREATE TABLE grades (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          spec_id TEXT NOT NULL UNIQUE,
          model_id INTEGER,
          maker_slug TEXT NOT NULL,
          model_name_ja TEXT,
          model_code TEXT NOT NULL,
          grade_name TEXT NOT NULL,
          sales_start_ym TEXT NOT NULL DEFAULT '',
          sales_end_ym TEXT,
          sales_status TEXT NOT NULL DEFAULT 'unknown',
          displacement_cc INTEGER,
          fuel_type TEXT,
          drive_type TEXT,
          transmission TEXT,
          msrp_yen INTEGER,
          wltc_km_l REAL,
          jc08_km_l REAL,
          source_url TEXT
        );
        """
    )
    conn.execute("INSERT INTO makers (slug, name_ja) VALUES ('toyota', 'トヨタ')")
    conn.execute("INSERT INTO models (id, name_ja, image_r2_key) VALUES (1, 'カリーナ', 'images/models/1_abc123.webp')")
    conn.execute(
        """
        INSERT INTO grades (
          spec_id, model_id, maker_slug, model_name_ja, model_code, grade_name, sales_start_ym,
          displacement_cc, fuel_type, drive_type, transmission, msrp_yen, source_url
        ) VALUES (
          'spec_111111111111', 1, 'toyota', 'カリーナ', 'E-AT210', '1.6 GT', '1996-08',
          1587, 'ハイオク', 'FF', '5MT', 1950000,
          'https://www.carsensor.net/catalog/toyota/carina/F002/M001G006/'
        )
        """
    )
    conn.execute(
        """
        INSERT INTO grades (
          spec_id, maker_slug, model_name_ja, model_code, grade_name, sales_start_ym,
          displacement_cc, fuel_type, drive_type, transmission, msrp_yen, source_url
        ) VALUES (
          'spec_222222222222', 'toyota', 'カリーナ', 'GF-AT210', '1.6 GT', '1998-08',
          1587, 'ハイオク', 'FF', '6MT', 2050000,
          'https://www.carsensor.net/catalog/toyota/carina/F002/M002G006/'
        )
        """
    )
    conn.commit()
    conn.close()


class TestBuildAndDeploy(unittest.TestCase):
    def test_build_site_hierarchy_search_and_sitemap(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "catalog.sqlite")
            out_dir = os.path.join(tmpdir, "dist")
            _create_sample_db(db_path)

            stats = build_site.build_site(db_path=db_path, out_dir=out_dir)
            self.assertEqual(stats["makers"], 1)
            self.assertEqual(stats["models"], 1)
            self.assertEqual(stats["model_codes"], 2)
            self.assertEqual(stats["grades"], 2)
            self.assertEqual(stats["pages"], 7)

            # 階層ファイルがすべて個別 HTML として生成されていること
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "carina", "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "carina", "spec_111111111111", "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "carina", "spec_222222222222", "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "code", "e-at210", "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "code", "gf-at210", "index.html")))

            # 検索インデックスが生成されていること
            with open(os.path.join(out_dir, "assets", "search-index.json"), encoding="utf-8") as fp:
                idx = json.load(fp)
            self.assertTrue(any("E-AT210" in item["t"] or "E-AT210" in item["s"] for item in idx))

            # トップページに HOT 検索ワードリンクが含まれること
            with open(os.path.join(out_dir, "index.html"), encoding="utf-8") as fp:
                top_html = fp.read()
            for hot in ("AE86", "RPS13", "PP1", "EG6", "JZA80"):
                self.assertIn(f"?q={hot}", top_html)

            # 日本語車種名・テーブル絞り込み・canonical・JSON-LD が含まれること
            with open(os.path.join(out_dir, "toyota", "carina", "index.html"), encoding="utf-8") as fp:
                model_html = fp.read()
                self.assertIn("トヨタ カリーナ", model_html)
                self.assertIn('id="grade-filter"', model_html)
                self.assertIn('rel="canonical" href="https://200kph.online/cardata/toyota/carina/"', model_html)
                self.assertIn('"@type": "BreadcrumbList"', model_html)

            with open(os.path.join(out_dir, "toyota", "carina", "spec_111111111111", "index.html"), encoding="utf-8") as fp:
                grade_html = fp.read()
                self.assertIn('"@type": "Car"', grade_html)
                self.assertIn('property="og:title"', grade_html)
                self.assertIn('/cardata/images/models/1_abc123.webp', grade_html)
                self.assertIn('property="og:image" content="https://200kph.online/cardata/images/models/1_abc123.webp"', grade_html)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "assets", "table-tools.js")))
            self.assertTrue(any("カリーナ" in item["t"] for item in idx))

            # サイトマップ XML が妥当であること
            tree = ET.parse(os.path.join(out_dir, "sitemap-1.xml"))
            locs = [el.text for el in tree.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
            self.assertEqual(len(locs), 7)
            self.assertIn("https://200kph.online/cardata/toyota/carina/spec_111111111111/", locs)

    def test_deploy_r2_hash_diff_and_max_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "catalog.sqlite")
            out_dir = os.path.join(tmpdir, "dist")
            state_db = os.path.join(tmpdir, "state.sqlite")
            _create_sample_db(db_path)
            build_site.build_site(db_path=db_path, out_dir=out_dir)

            uploaded_calls = []

            def fake_uploader(abs_path, remote_dest):
                uploaded_calls.append(remote_dest)

            # 1回目: max_files=3 で 3件だけアップロード
            r1 = deploy_r2.deploy(
                dist_dir=out_dir,
                state_db=state_db,
                max_files=3,
                uploader=fake_uploader,
            )
            self.assertEqual(r1["uploaded"], 3)
            self.assertEqual(r1["skipped"], 0)

            # 2回目: 残りすべてをアップロード（最初の3件はスキップされる）
            r2 = deploy_r2.deploy(
                dist_dir=out_dir,
                state_db=state_db,
                uploader=fake_uploader,
            )
            self.assertEqual(r2["skipped"], 3)
            self.assertGreater(r2["uploaded"], 0)

            # 3回目: 変更なしなら 0件アップロード
            r3 = deploy_r2.deploy(
                dist_dir=out_dir,
                state_db=state_db,
                uploader=fake_uploader,
            )
            self.assertEqual(r3["uploaded"], 0)
            self.assertEqual(r3["pending_diff"], 0)

    def test_deploy_lock_prevents_concurrent_run(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            state_db = os.path.join(tmpdir, "state.sqlite")
            fp = deploy_r2._acquire_lock(state_db)
            try:
                with self.assertRaises(RuntimeError):
                    deploy_r2._acquire_lock(state_db)
            finally:
                fp.close()

    def test_deploy_commits_partial_progress_on_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "catalog.sqlite")
            out_dir = os.path.join(tmpdir, "dist")
            state_db = os.path.join(tmpdir, "state.sqlite")
            _create_sample_db(db_path)
            build_site.build_site(db_path=db_path, out_dir=out_dir)

            calls = 0

            def failing_uploader(abs_path, key):
                nonlocal calls
                calls += 1
                if calls >= 3:
                    raise RuntimeError("simulated 429")

            with self.assertRaises(RuntimeError):
                deploy_r2.deploy(
                    dist_dir=out_dir,
                    state_db=state_db,
                    workers=1,
                    uploader=failing_uploader,
                )

            conn = deploy_r2.open_state_db(state_db)
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM uploaded_files").fetchone()[0]
                self.assertEqual(cnt, 2)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
