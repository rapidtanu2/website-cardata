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
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "carina", "1-6-gt-e-at210", "index.html")))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "toyota", "carina", "1-6-gt-gf-at210", "index.html")))
            # 旧 spec_id URL 互換リダイレクトも存在すること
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

            with open(os.path.join(out_dir, "toyota", "carina", "1-6-gt-e-at210", "index.html"), encoding="utf-8") as fp:
                grade_html = fp.read()
                self.assertIn('"@type": "Car"', grade_html)
                self.assertIn('property="og:title"', grade_html)
                self.assertIn('/cardata/images/models/1_abc123.webp', grade_html)
                self.assertIn('property="og:image" content="https://200kph.online/cardata/images/models/1_abc123.webp"', grade_html)
            with open(os.path.join(out_dir, "toyota", "carina", "spec_111111111111", "index.html"), encoding="utf-8") as fp:
                self.assertIn("../1-6-gt-e-at210/", fp.read())
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "assets", "table-tools.js")))
            self.assertTrue(any("カリーナ" in item["t"] for item in idx))

            # サイトマップ XML が妥当であること
            tree = ET.parse(os.path.join(out_dir, "sitemap-1.xml"))
            locs = [el.text for el in tree.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
            self.assertEqual(len(locs), 7)
            self.assertIn("https://200kph.online/cardata/toyota/carina/1-6-gt-e-at210/", locs)

            # HOT検索タグがスペース区切りになっていること
            self.assertIn('</a> <a class="hot-tag"', top_html)

    def test_generations_and_extended_specs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "catalog.sqlite")
            out_dir = os.path.join(tmpdir, "dist")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE makers (id INTEGER PRIMARY KEY, slug TEXT UNIQUE, name_ja TEXT);
                CREATE TABLE models (id INTEGER PRIMARY KEY, name_ja TEXT, image_r2_key TEXT);
                CREATE TABLE grades (
                  id INTEGER PRIMARY KEY, spec_id TEXT UNIQUE, model_id INTEGER,
                  maker_slug TEXT, model_name_ja TEXT, model_code TEXT, grade_name TEXT,
                  sales_start_ym TEXT DEFAULT '', sales_end_ym TEXT, sales_status TEXT DEFAULT 'unknown',
                  displacement_cc INTEGER, fuel_type TEXT, drive_type TEXT, transmission TEXT,
                  msrp_yen INTEGER, wltc_km_l REAL, jc08_km_l REAL, fuel_10_15_km_l REAL,
                  generation_code TEXT, engine_code TEXT, engine_type TEXT, turbo_type TEXT,
                  max_power TEXT, max_torque TEXT, length_mm INTEGER, width_mm INTEGER, height_mm INTEGER,
                  wheelbase_mm INTEGER, weight_kg INTEGER, turning_radius_m REAL,
                  tire_size_front TEXT, tire_size_rear TEXT, wheel_size TEXT,
                  fuel_tank_l INTEGER, seating_capacity INTEGER, extra_specs_json TEXT, source_url TEXT
                );
                INSERT INTO makers (slug, name_ja) VALUES ('toyota', 'トヨタ');
                INSERT INTO models (id, name_ja) VALUES (1, 'アリオン');
                INSERT INTO grades (
                  spec_id, model_id, maker_slug, model_name_ja, model_code, grade_name, sales_start_ym,
                  generation_code, engine_code, turbo_type, max_power, max_torque,
                  length_mm, width_mm, height_mm, wheelbase_mm, weight_kg,
                  tire_size_front, wheel_size, extra_specs_json, source_url
                ) VALUES
                  ('spec_gen1', 1, 'toyota', 'アリオン', 'CBA-NZT240', '1.5 A15', '2001-12',
                   'F001', '1NZ-FE', 'なし', '109ps', '141（14.4）/4200',
                   4550, 1700, 1470, 2700, 1140, '185/70R14', '14インチ',
                   '{"suspension_front":"ストラット式","suspension_rear":"トーションビーム式","steering_position":"右","power_weight_ratio":10.46,"torque_weight_ratio":79.17,"elk_test_kmh":75,"elk_test_source":"Teknikens Varld","elk_test_url":"https://teknikensvarld.expressen.se/algtest/","ncap_stars":5,"ncap_score":"95/100","ncap_url":"https://www.nasva.go.jp/mamoru/","colors_standard":"シルバーメタリック","colors_option":"パールマイカ","feature_tags":["直列","4気筒","DOHC"]}',
                   'https://www.carsensor.net/catalog/toyota/allion/F001/M001G019/'),
                  ('spec_gen2', 1, 'toyota', 'アリオン', 'DBA-NZT260', 'A15', '2007-06',
                   'F002', '1NZ-FE', 'なし', '110ps', '140（14.3）/4400',
                   4565, 1695, 1475, 2700, 1180, '185/65R15', '15インチ', NULL,
                   'https://www.carsensor.net/catalog/toyota/allion/F002/M001G001/');
                """
            )
            conn.commit()
            conn.close()

            build_site.build_site(db_path=db_path, out_dir=out_dir)
            with open(os.path.join(out_dir, "toyota", "allion", "index.html"), encoding="utf-8") as fp:
                model_html = fp.read()
            self.assertIn("第1世代 (F001", model_html)
            self.assertIn("第2世代 (F002", model_html)
            self.assertIn('class="gen-nav"', model_html)

            with open(os.path.join(out_dir, "toyota", "allion", "1-5-a15-cba-nzt240", "index.html"), encoding="utf-8") as fp:
                spec_html = fp.read()
            for expected in ("1NZ-FE", "109ps", "4,550 × 1,700 × 1,470 mm", "2,700 mm", "1,140 kg", "185/70R14", "14インチ", "ストラット式", "シルバーメタリック", "パールマイカ", "spec-tag", "10.46 kg/ps", "79.17 kg/kg・m", "ハンドル位置: 右", "75 km/h", "★★★★★ (5)"):
                self.assertIn(expected, spec_html)
            with open(os.path.join(out_dir, "assets", "search-index.json"), encoding="utf-8") as fp:
                s_idx = json.load(fp)
            self.assertTrue(any("DOHC" in item["s"] for item in s_idx))
            with open(os.path.join(out_dir, "index.html"), encoding="utf-8") as fp:
                self.assertIn("特徴タグ:", fp.read())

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
