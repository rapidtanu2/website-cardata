#!/usr/bin/env python3
"""catalog.sqlite から /cardata/ 用の完全静的 HTML・検索インデックス・サイトマップを生成する。

  python3 build_site.py --db ~/.local/share/car-catalog/catalog.sqlite --out ./dist
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict

SOURCE_URL_MODEL_RE = re.compile(r"/catalog/[a-z0-9_-]+/([a-z0-9_-]+)/")
SAFE_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
SITEMAP_CHUNK_SIZE = 45000
HOT_SEARCH_WORDS = ("AE86", "RPS13", "PP1", "EG6", "JZA80", "AT210", "FD3S", "BNR32", "S15", "DC2")
FEATURE_SEARCH_TAGS = ("FR", "4WD", "MT", "ターボ", "DOHC", "4気筒", "フルハイブリッド", "5ナンバー", "3ナンバー", "軽自動車", "貨物")
MAKER_NAMES_JA = {
    "toyota": "トヨタ",
    "lexus": "レクサス",
    "nissan": "日産",
    "honda": "ホンダ",
    "mazda": "マツダ",
    "subaru": "スバル",
    "suzuki": "スズキ",
    "daihatsu": "ダイハツ",
    "mitsubishi": "三菱",
    "isuzu": "いすゞ",
    "mitsuoka": "光岡",
    "mercedes-benz": "メルセデス・ベンツ",
    "mercedes-amg": "メルセデスAMG",
    "bmw": "BMW",
    "audi": "アウディ",
    "volkswagen": "フォルクスワーゲン",
    "porsche": "ポルシェ",
    "volvo": "ボルボ",
    "mini": "MINI",
    "peugeot": "プジョー",
    "citroen": "シトロエン",
    "ds": "DS",
    "renault": "ルノー",
    "fiat": "フィアット",
    "abarth": "アバルト",
    "alfa-romeo": "アルファロメオ",
    "ferrari": "フェラーリ",
    "lamborghini": "ランボルギーニ",
    "land-rover": "ランドローバー",
    "jaguar": "ジャガー",
    "jeep": "ジープ",
    "chevrolet": "シボレー",
    "ford": "フォード",
    "tesla": "テスラ",
    "byd": "BYD",
}


def slugify(text: str, fallback: str = "item") -> str:
    """URL パスとして安全な ASCII スラッグを生成する。"""
    s = SAFE_SLUG_RE.sub("-", text.lower()).strip("-")
    return s or fallback


def extract_model_slug(row: dict) -> str:
    """source_url または model_code から車種スラッグを決定する。"""
    src = row.get("source_url") or ""
    m = SOURCE_URL_MODEL_RE.search(src)
    if m:
        return m.group(1)
    return slugify(row.get("model_code") or "model")


def assign_grade_slugs(grades: list[dict]) -> None:
    """各 (maker_slug, model_slug) 内でグレード名+型式ベースの一意な URL スラッグを割り当てる。"""
    used_per_model: dict[tuple[str, str], set[str]] = defaultdict(set)
    for g in grades:
        key = (g["maker_slug"], g["_model_slug"])
        used = used_per_model[key]
        g_part = slugify(g.get("grade_name") or "", fallback="")
        c_part = slugify(g.get("model_code") or "", fallback="")
        base = f"{g_part}-{c_part}".strip("-") if (g_part or c_part) else slugify(g["spec_id"], fallback=g["spec_id"])

        cand = base
        if cand in used and g.get("sales_start_ym"):
            ym_part = slugify(str(g["sales_start_ym"]), fallback="")
            if ym_part:
                cand = f"{base}-{ym_part}"
        if cand in used:
            cand = f"{base}-{slugify(g['spec_id'][-4:], fallback=g['spec_id'][-4:])}"
        suffix = 2
        while cand in used:
            cand = f"{base}-{suffix}"
            suffix += 1
        used.add(cand)
        g["_grade_slug"] = cand


def extract_grade_slug(row: dict) -> str:
    """不変 spec_id ベースの一意なグレードスラッグを返す。"""
    return slugify(row["spec_id"], fallback=row["spec_id"])


def fmt_price(yen: int | None) -> str:
    if yen is None:
        return "-"
    return f"{yen / 10000:.1f}万円（{yen:,}円）"


def fmt_val(val, suffix: str = "") -> str:
    if val is None or val == "":
        return "-"
    return f"{val}{suffix}"


def render_page(
    *,
    title: str,
    description: str,
    base_path: str,
    breadcrumbs: list[tuple[str, str | None]],
    body_html: str,
    canonical_url: str = "",
    og_image: str = "",
    json_ld: list[dict] | None = None,
    extra_scripts: str = "",
) -> str:
    """共通レイアウトの HTML5 ドキュメントを生成する。"""
    bc_parts = []
    origin = ""
    if canonical_url:
        m_org = re.match(r"^(https?://[^/]+)", canonical_url)
        if m_org:
            origin = m_org.group(1)

    bc_ld_items = []
    for pos, (label, href) in enumerate(breadcrumbs, start=1):
        esc_label = html.escape(label)
        if href is not None:
            bc_parts.append(f'<a href="{html.escape(href)}">{esc_label}</a>')
            item_url = f"{origin}{href}" if origin and href.startswith("/") else href
        else:
            bc_parts.append(f"<span>{esc_label}</span>")
            item_url = canonical_url or ""
        if item_url:
            bc_ld_items.append({"@type": "ListItem", "position": pos, "name": label, "item": item_url})
    bc_html = " / ".join(bc_parts)

    ld_blocks = []
    if bc_ld_items:
        ld_blocks.append({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": bc_ld_items})
    if json_ld:
        ld_blocks.extend(json_ld)

    ld_tags = "".join(
        f'\n  <script type="application/ld+json">{json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")}</script>'
        for obj in ld_blocks
    )

    canonical_tag = f'\n  <link rel="canonical" href="{html.escape(canonical_url)}">' if canonical_url else ""
    og_url_tag = f'\n  <meta property="og:url" content="{html.escape(canonical_url)}">' if canonical_url else ""
    og_img_tag = f'\n  <meta property="og:image" content="{html.escape(og_image)}">' if og_image else ""

    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} | 自動車スペックDB</title>
  <meta name="description" content="{html.escape(description)}">{canonical_tag}
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="200kph.online / cardata">
  <meta property="og:title" content="{html.escape(title)} | 自動車スペックDB">
  <meta property="og:description" content="{html.escape(description)}">{og_url_tag}{og_img_tag}
  <meta name="twitter:card" content="summary">
  <link rel="icon" href="/favicon.ico" sizes="any">
  <link rel="icon" href="/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="{html.escape(base_path)}/assets/style.css">{ld_tags}
</head>
<body>
  <header>
    <strong><a href="{html.escape(base_path)}/">200kph.online / cardata</a></strong>
  </header>
  <main>
    <nav class="breadcrumb" aria-label="パンくずリスト">{bc_html}</nav>
    {body_html}
  </main>
  <footer>
    <p>自動車カタログ・スペックデータベース（静的アーカイブ）</p>
  </footer>
  {extra_scripts}
</body>
</html>
"""


def write_html(out_dir: str, rel_path: str, content: str) -> None:
    """<out_dir>/<rel_path> を UTF-8 で書き出す。"""
    full_path = os.path.join(out_dir, rel_path.lstrip("/"))
    os.makedirs(os.path.dirname(full_path), exist_ok=True)
    with open(full_path, "w", encoding="utf-8") as fp:
        fp.write(content)


def write_sitemaps(out_dir: str, base_url: str, urls: list[str]) -> list[str]:
    """sitemap_index.xml と分割 sitemap-N.xml を生成し、作成したファイル名一覧を返す。"""
    base_url = base_url.rstrip("/")
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d")
    files: list[str] = []

    chunks = [urls[i : i + SITEMAP_CHUNK_SIZE] for i in range(0, max(1, len(urls)), SITEMAP_CHUNK_SIZE)]
    idx_root = ET.Element("sitemapindex", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")

    for i, chunk in enumerate(chunks, start=1):
        sm_name = f"sitemap-{i}.xml"
        files.append(sm_name)
        urlset = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        for u in chunk:
            url_el = ET.SubElement(urlset, "url")
            ET.SubElement(url_el, "loc").text = f"{base_url}{u}"
        ET.ElementTree(urlset).write(
            os.path.join(out_dir, sm_name), encoding="utf-8", xml_declaration=True
        )

        sm_el = ET.SubElement(idx_root, "sitemap")
        ET.SubElement(sm_el, "loc").text = f"{base_url}/{sm_name}"
        ET.SubElement(sm_el, "lastmod").text = today

    files.append("sitemap_index.xml")
    ET.ElementTree(idx_root).write(
        os.path.join(out_dir, "sitemap_index.xml"), encoding="utf-8", xml_declaration=True
    )
    return files


def load_grades(db_path: str) -> tuple[list[dict], dict[str, str]]:
    """SQLite から grades と makers 名称を読み込む。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        maker_names: dict[str, str] = dict(MAKER_NAMES_JA)
        try:
            for r in conn.execute("SELECT slug, name_ja FROM makers"):
                if r["name_ja"]:
                    maker_names[str(r["slug"])] = str(r["name_ja"])
        except sqlite3.OperationalError:
            pass

        grade_cols = {r["name"] for r in conn.execute("PRAGMA table_info(grades)")}
        extra_cols = [
            "model_name_ja",
            "fuel_10_15_km_l",
            "generation_code",
            "engine_code",
            "engine_type",
            "turbo_type",
            "max_power",
            "max_torque",
            "length_mm",
            "width_mm",
            "height_mm",
            "wheelbase_mm",
            "weight_kg",
            "turning_radius_m",
            "tire_size_front",
            "tire_size_rear",
            "wheel_size",
            "fuel_tank_l",
            "seating_capacity",
            "extra_specs_json",
        ]
        extra_select = ", ".join(
            f"g.{c}" if c in grade_cols else f"NULL AS {c}" for c in extra_cols
        )
        model_cols = {r["name"] for r in conn.execute("PRAGMA table_info(models)")}
        has_img = "model_id" in grade_cols and "image_r2_key" in model_cols
        img_col = "m.image_r2_key" if has_img else "NULL AS image_r2_key"
        img_join = "LEFT JOIN models m ON m.id = g.model_id" if has_img else ""
        rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT g.spec_id, g.maker_slug, {extra_select}, g.model_code, g.grade_name,
                       g.sales_start_ym, g.sales_end_ym, g.sales_status,
                       g.displacement_cc, g.fuel_type, g.drive_type, g.transmission,
                       g.msrp_yen, g.wltc_km_l, g.jc08_km_l, g.source_url, {img_col}
                  FROM grades g
                  {img_join}
                 ORDER BY g.maker_slug, g.model_code, g.sales_start_ym, g.grade_name
                """
            )
        ]
        return rows, maker_names
    finally:
        conn.close()


def build_site(
    *,
    db_path: str,
    out_dir: str,
    base_path: str = "/cardata",
    base_url: str = "https://200kph.online/cardata",
    assets_src: str | None = None,
) -> dict[str, int]:
    """静的サイト全体を生成し、生成件数サマリーを返す。"""
    base_path = "/" + base_path.strip("/") if base_path.strip("/") else ""
    base_url = base_url.rstrip("/")
    grades, maker_names = load_grades(db_path)

    os.makedirs(out_dir, exist_ok=True)
    if assets_src is None:
        assets_src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    assets_dst = os.path.join(out_dir, "assets")
    os.makedirs(assets_dst, exist_ok=True)
    for fname in ("style.css", "search.js", "table-tools.js"):
        src_file = os.path.join(assets_src, fname)
        if os.path.isfile(src_file):
            shutil.copy2(src_file, os.path.join(assets_dst, fname))

    # 階層グルーピング
    by_maker: dict[str, list[dict]] = defaultdict(list)
    by_maker_model: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_maker_code: dict[tuple[str, str], list[dict]] = defaultdict(list)

    for g in grades:
        m_slug = extract_model_slug(g)
        g["_model_slug"] = m_slug
    assign_grade_slugs(grades)
    for g in grades:
        maker = g["maker_slug"]
        m_slug = g["_model_slug"]
        by_maker[maker].append(g)
        by_maker_model[(maker, m_slug)].append(g)
        by_maker_code[(maker, g["model_code"])].append(g)

    sitemap_urls: list[str] = ["/"]
    search_items: list[dict] = []

    # 1. トップページ + 検索UI
    maker_cards = []
    for maker in sorted(by_maker):
        label = maker_names.get(maker, maker.upper())
        cnt = len(by_maker[maker])
        maker_cards.append(
            f'<a class="card" href="{html.escape(base_path)}/{html.escape(maker)}/">'
            f"<strong>{html.escape(label)}</strong><br><span class=\"meta\">{cnt} グレード</span></a>"
        )

    hot_links = " ".join(
        f'<a class="hot-tag" data-query="{html.escape(w)}" href="{html.escape(base_path)}/?q={html.escape(w)}">{html.escape(w)}</a>'
        for w in HOT_SEARCH_WORDS
    )
    feature_links = " ".join(
        f'<a class="hot-tag" data-query="{html.escape(w)}" href="{html.escape(base_path)}/?q={html.escape(w)}">{html.escape(w)}</a>'
        for w in FEATURE_SEARCH_TAGS
    )
    top_body = f"""
    <h1>自動車スペックデータベース</h1>
    <section class="search-box">
      <label for="cardata-search"><strong>フリーワード検索</strong>（メーカー・車種・型式・グレード・特徴タグ）</label>
      <input id="cardata-search" type="search" data-base="{html.escape(base_path)}" placeholder="例: toyota / E-AT210 / FR MT / ターボ / カリーナ">
      <div class="hot-tags"><span class="meta">HOT検索:</span> {hot_links}</div>
      <div class="hot-tags"><span class="meta">特徴タグ:</span> {feature_links}</div>
      <div id="search-results"></div>
    </section>
    <h2>メーカー一覧（{len(by_maker)} メーカー / {len(grades)} グレード）</h2>
    <div class="grid">{''.join(maker_cards) if maker_cards else '<p class="meta">データがありません。</p>'}</div>
    """
    write_html(
        out_dir,
        "index.html",
        render_page(
            title="トップ",
            description="自動車のメーカー・車種・型式・グレード別スペック検索データベース",
            base_path=base_path,
            breadcrumbs=[("トップ", None)],
            body_html=top_body,
            canonical_url=f"{base_url}/",
            extra_scripts=f'<script src="{html.escape(base_path)}/assets/search.js" defer></script>',
        ),
    )

    # 2. メーカーページ（車種一覧 ＋ 型式一覧）
    for maker in sorted(by_maker):
        maker_label = maker_names.get(maker, maker.upper())
        sitemap_urls.append(f"/{maker}/")

        models_for_maker = sorted(
            {m_slug for (mk, m_slug) in by_maker_model if mk == maker}
        )
        codes_for_maker = sorted(
            {code for (mk, code) in by_maker_code if mk == maker}
        )

        model_labels: dict[str, str] = {}
        for ms in models_for_maker:
            names = [g["model_name_ja"] for g in by_maker_model[(maker, ms)] if g.get("model_name_ja")]
            model_labels[ms] = names[0] if names else ms

        model_links = [
            f'<a class="card" href="{html.escape(base_path)}/{html.escape(maker)}/{html.escape(ms)}/">'
            f"<strong>{html.escape(model_labels[ms])}</strong><br><span class=\"meta\">{len(by_maker_model[(maker, ms)])} グレード</span></a>"
            for ms in models_for_maker
        ]
        code_links = [
            f'<a class="card" href="{html.escape(base_path)}/{html.escape(maker)}/code/{html.escape(slugify(code, code))}/">'
            f"<strong>{html.escape(code)}</strong><br><span class=\"meta\">{len(by_maker_code[(maker, code)])} グレード</span></a>"
            for code in codes_for_maker
        ]

        maker_body = f"""
        <h1>{html.escape(maker_label)} の車種・型式一覧</h1>
        <h2>車種から探す（{len(models_for_maker)} 車種）</h2>
        <div class="grid">{''.join(model_links)}</div>
        <h2>型式から探す（{len(codes_for_maker)} 型式）</h2>
        <div class="grid">{''.join(code_links)}</div>
        """
        write_html(
            out_dir,
            f"{maker}/index.html",
            render_page(
                title=f"{maker_label} 車種・型式一覧",
                description=f"{maker_label} の車種別・型式別スペック一覧",
                base_path=base_path,
                breadcrumbs=[("トップ", f"{base_path}/"), (maker_label, None)],
                body_html=maker_body,
                canonical_url=f"{base_url}/{maker}/",
            ),
        )

        # 3A. 車種ページ + 4A. グレード個別ページ
        for m_slug in models_for_maker:
            m_grades = by_maker_model[(maker, m_slug)]
            m_label = model_labels[m_slug]
            m_img_keys = [g["image_r2_key"] for g in m_grades if g.get("image_r2_key")]
            m_img_key = m_img_keys[0] if m_img_keys else ""
            m_img_src = f"{base_path}/{m_img_key.lstrip('/')}" if m_img_key else ""
            m_og_img = f"{base_url}/{m_img_key.lstrip('/')}" if m_img_key else ""
            m_photo_html = (
                f'<figure class="car-photo"><img src="{html.escape(m_img_src)}" alt="{html.escape(maker_label)} {html.escape(m_label)}" loading="lazy"></figure>'
                if m_img_src
                else ""
            )
            sitemap_urls.append(f"/{maker}/{m_slug}/")
            search_items.append(
                {"t": f"{maker_label} {m_label}", "s": f"{m_slug} / {len(m_grades)}グレード", "p": f"/{maker}/{m_slug}/"}
            )

            gen_groups: dict[str, list[dict]] = defaultdict(list)
            gen_rows_html: dict[str, list[str]] = defaultdict(list)
            for g in m_grades:
                g_slug = g["_grade_slug"]
                g_url = f"{base_path}/{maker}/{m_slug}/{g_slug}/"
                code_slug = slugify(g["model_code"], g["model_code"])
                c_url = f"{base_path}/{maker}/code/{code_slug}/"

                gen_code = (g.get("generation_code") or "").strip()
                if not gen_code and g.get("source_url"):
                    m_gen = re.search(r"/catalog/[^/]+/[^/]+/(F\d+)/", str(g["source_url"]))
                    if m_gen:
                        gen_code = m_gen.group(1)
                gen_key = gen_code or "__other__"
                gen_groups[gen_key].append(g)
                gen_rows_html[gen_key].append(
                    f"<tr>"
                    f'<td><a href="{html.escape(g_url)}">{html.escape(g["grade_name"])}</a></td>'
                    f'<td><a href="{html.escape(c_url)}">{html.escape(g["model_code"])}</a></td>'
                    f"<td>{html.escape(g['sales_start_ym'] or '-')}</td>"
                    f"<td>{html.escape(fmt_val(g['displacement_cc'], 'cc'))}</td>"
                    f"<td>{html.escape(fmt_val(g['drive_type']))}</td>"
                    f"<td>{html.escape(fmt_val(g['transmission']))}</td>"
                    f"</tr>"
                )

                # グレード個別ページ
                extra: dict = {}
                if g.get("extra_specs_json"):
                    try:
                        extra = json.loads(g["extra_specs_json"])
                    except Exception:
                        extra = {}
                ftags_str = " ".join(str(t) for t in (extra.get("feature_tags") or []))
                trans_str = g.get("transmission") or ""
                sitemap_urls.append(f"/{maker}/{m_slug}/{g_slug}/")
                search_items.append(
                    {
                        "t": f"{maker_label} {m_label} {g['grade_name']}",
                        "s": " ".join(p for p in (g["model_code"], g["sales_start_ym"] or "-", trans_str, ftags_str) if p),
                        "p": f"/{maker}/{m_slug}/{g_slug}/",
                    }
                )
                l_mm, w_mm, h_mm = g.get("length_mm"), g.get("width_mm"), g.get("height_mm")
                dim_str = (
                    f"{l_mm:,} × {w_mm:,} × {h_mm:,} mm"
                    if l_mm and w_mm and h_mm
                    else "-"
                )
                wb_str = f"{g['wheelbase_mm']:,} mm" if g.get("wheelbase_mm") else "-"
                wt_str = f"{g['weight_kg']:,} kg" if g.get("weight_kg") else "-"
                tire_f = g.get("tire_size_front")
                tire_r = g.get("tire_size_rear")
                if tire_f and tire_r and tire_f != tire_r:
                    tire_str = f"前: {tire_f} / 後: {tire_r}"
                else:
                    tire_str = tire_f or tire_r or "-"

                tags_html = ""
                if extra.get("feature_tags"):
                    tag_chips = " ".join(
                        f'<span class="spec-tag">{html.escape(str(t))}</span>'
                        for t in extra["feature_tags"]
                    )
                    tags_html = f'<div class="spec-tags">{tag_chips}</div>'

                ind_val = extra.get("four_wheel_independent")
                ind_str = "四輪独立" if ind_val is True else ("非独立（トーションビーム/リジッド等）" if ind_val is False else "-")
                susp_f = extra.get("suspension_front")
                susp_r = extra.get("suspension_rear")
                susp_str = f"前: {susp_f or '-'} / 後: {susp_r or '-'}" if (susp_f or susp_r) else "-"
                brk_f = extra.get("brake_front")
                brk_r = extra.get("brake_rear")
                brk_str = f"前: {brk_f or '-'} / 後: {brk_r or '-'}" if (brk_f or brk_r) else "-"

                adas_dict = extra.get("adas") or {}
                adas_str = "、".join(f"{k}: {v}" for k, v in adas_dict.items()) if adas_dict else "-"
                comfort_dict = extra.get("comfort") or {}
                comfort_str = "、".join(f"{k}: {v}" for k, v in comfort_dict.items()) if comfort_dict else "-"

                pwr_str = fmt_val(extra.get("power_weight_ratio"), " kg/ps")
                twr_str = fmt_val(extra.get("torque_weight_ratio"), " kg/kg・m")
                accel_str = fmt_val(extra.get("accel_0_100_sec"), " 秒")
                top_spd_str = fmt_val(extra.get("top_speed_kmh"), " km/h")

                km77_spd = extra.get("km77_elk_kmh")
                km77_url = extra.get("km77_url")
                elk_spd = extra.get("elk_test_kmh") or km77_spd
                elk_url = extra.get("elk_test_url") or km77_url
                elk_src = extra.get("elk_test_source") or ("km77" if km77_spd or km77_url else "")
                elk_spd_str = fmt_val(elk_spd, " km/h")
                if elk_url:
                    lbl = elk_src or "詳細"
                    km77_html = f'{html.escape(elk_spd_str)} (<a href="{html.escape(elk_url)}" target="_blank" rel="noopener">{html.escape(lbl)}</a>)'
                else:
                    km77_html = html.escape(elk_spd_str)

                ncap_stars = extra.get("ncap_stars")
                ncap_score = extra.get("ncap_score")
                ncap_url = extra.get("ncap_url")
                star_txt = ("★" * int(ncap_stars) + f" ({ncap_stars})") if ncap_stars else "-"
                ncap_parts = [star_txt]
                if ncap_score:
                    ncap_parts.append(f"スコア: {ncap_score}")
                ncap_body = html.escape(" / ".join(ncap_parts))
                if ncap_url:
                    ncap_body += f' (<a href="{html.escape(ncap_url)}" target="_blank" rel="noopener">評価ページ</a>)'

                grade_body = f"""
                <h1>{html.escape(maker_label)} {html.escape(m_label)} {html.escape(g['grade_name'])}</h1>
                <p class="meta">spec_id: {html.escape(g['spec_id'])}</p>
                {tags_html}
                {m_photo_html}
                <h2>基本・区分・ボディ</h2>
                <table>
                  <tr><th>メーカー</th><td><a href="{html.escape(base_path)}/{html.escape(maker)}/">{html.escape(maker_label)}</a></td></tr>
                  <tr><th>車種</th><td><a href="{html.escape(base_path)}/{html.escape(maker)}/{html.escape(m_slug)}/">{html.escape(m_label)}</a></td></tr>
                  <tr><th>世代</th><td>{html.escape(gen_code or '-')}</td></tr>
                  <tr><th>型式</th><td><a href="{html.escape(c_url)}">{html.escape(g['model_code'])}</a></td></tr>
                  <tr><th>グレード名</th><td>{html.escape(g['grade_name'])}</td></tr>
                  <tr><th>販売開始年月</th><td>{html.escape(g['sales_start_ym'] or '-')}</td></tr>
                  <tr><th>販売終了年月</th><td>{html.escape(g['sales_end_ym'] or '-')}</td></tr>
                  <tr><th>販売状態</th><td>{html.escape(g['sales_status'])}</td></tr>
                  <tr><th>用途・ナンバー区分</th><td>{html.escape(extra.get('usage_type') or '-')} / {html.escape(extra.get('number_plate') or '-')}</td></tr>
                  <tr><th>ボディタイプ / ドア数</th><td>{html.escape(extra.get('body_type') or '-')} / {html.escape(extra.get('doors') or '-')}</td></tr>
                  <tr><th>新車価格</th><td>{html.escape(fmt_price(g['msrp_yen']))}</td></tr>
                </table>
                <h2>パワートレイン・走行性能</h2>
                <table>
                  <tr><th>エンジン型式</th><td>{html.escape(fmt_val(g.get('engine_code')))}</td></tr>
                  <tr><th>エンジン種類</th><td>{html.escape(fmt_val(g.get('engine_type')))}</td></tr>
                  <tr><th>過給器</th><td>{html.escape(fmt_val(g.get('turbo_type')))}</td></tr>
                  <tr><th>ハイブリッド種別</th><td>{html.escape(extra.get('hybrid_type') or '-')}</td></tr>
                  <tr><th>総排気量</th><td>{html.escape(fmt_val(g['displacement_cc'], ' cc'))}</td></tr>
                  <tr><th>最高出力</th><td>{html.escape(fmt_val(g.get('max_power')))}</td></tr>
                  <tr><th>最大トルク</th><td>{html.escape(fmt_val(g.get('max_torque')))}</td></tr>
                  <tr><th>パワーウェイトレシオ / トルクウェイトレシオ</th><td>{html.escape(pwr_str)} / {html.escape(twr_str)}</td></tr>
                  <tr><th>0-100km/h 加速 / 最高速度</th><td>{html.escape(accel_str)} / {html.escape(top_spd_str)}</td></tr>
                  <tr><th>内径×行程 / 圧縮比</th><td>{html.escape(extra.get('bore_stroke') or '-')} / {html.escape(extra.get('compression_ratio') or '-')}</td></tr>
                  <tr><th>使用燃料 / タンク容量</th><td>{html.escape(fmt_val(g['fuel_type']))} / {html.escape(fmt_val(g.get('fuel_tank_l'), ' L'))}</td></tr>
                  <tr><th>駆動方式 / LSD</th><td>{html.escape(fmt_val(g['drive_type']))} / {html.escape(extra.get('lsd') or '-')}</td></tr>
                  <tr><th>トランスミッション</th><td>{html.escape(fmt_val(g['transmission']))}（位置: {html.escape(extra.get('shift_position') or '-')} / マニュアルモード: {html.escape(extra.get('manual_mode') or '-')}）</td></tr>
                  <tr><th>燃費（WLTC / JC08 / 10・15）</th><td>{html.escape(fmt_val(g['wltc_km_l'], ' km/L'))} / {html.escape(fmt_val(g['jc08_km_l'], ' km/L'))} / {html.escape(fmt_val(g.get('fuel_10_15_km_l'), ' km/L'))}</td></tr>
                </table>
                <h2>寸法・重量・足回り・操舵</h2>
                <table>
                  <tr><th>全長 × 全幅 × 全高</th><td>{html.escape(dim_str)}</td></tr>
                  <tr><th>室内（長×幅×高）</th><td>{html.escape(extra.get('interior_dim') or '-')}</td></tr>
                  <tr><th>ホイールベース</th><td>{html.escape(wb_str)}</td></tr>
                  <tr><th>トレッド（前/後）</th><td>{html.escape(extra.get('tread_f_r') or '-')}</td></tr>
                  <tr><th>最低地上高</th><td>{html.escape(extra.get('ground_clearance') or '-')}</td></tr>
                  <tr><th>車両重量 / 総重量</th><td>{html.escape(wt_str)} / {html.escape(fmt_val(extra.get('gross_weight_kg'), ' kg'))}</td></tr>
                  <tr><th>最大積載量 / 定員 / 列数</th><td>{html.escape(fmt_val(extra.get('max_payload_kg'), ' kg'))} / {html.escape(fmt_val(g.get('seating_capacity'), ' 名'))} / {html.escape(extra.get('seat_rows') or '-')}</td></tr>
                  <tr><th>最小回転半径</th><td>{html.escape(fmt_val(g.get('turning_radius_m'), ' m'))}</td></tr>
                  <tr><th>サスペンション（前 / 後）</th><td>{html.escape(susp_str)}（{html.escape(ind_str)}）</td></tr>
                  <tr><th>ステアリング / パワステ</th><td>{html.escape(extra.get('steering_gear') or '-')} / {html.escape(extra.get('power_steering') or '-')}（ハンドル位置: {html.escape(extra.get('steering_position') or '-')} / VGS/VGRS: {html.escape(extra.get('vgs_vgrs') or '-')}）</td></tr>
                  <tr><th>ブレーキ（前 / 後）</th><td>{html.escape(brk_str)}</td></tr>
                  <tr><th>タイヤサイズ</th><td>{html.escape(tire_str)}</td></tr>
                  <tr><th>ホイールサイズ</th><td>{html.escape(fmt_val(g.get('wheel_size')))}</td></tr>
                </table>
                <h2>カラーバリエーション・装備・安全</h2>
                <table>
                  <tr><th>標準色（無料色）</th><td>{html.escape(extra.get('colors_standard') or '-')}</td></tr>
                  <tr><th>オプション色（有償色）</th><td>{html.escape(extra.get('colors_option') or '-')}</td></tr>
                  <tr><th>エアコン・クーラー</th><td>{html.escape(extra.get('air_conditioner') or '-')}</td></tr>
                  <tr><th>スライドドア</th><td>{html.escape(extra.get('power_slide_door') or '-')}</td></tr>
                  <tr><th>快適・外装装備</th><td>{html.escape(comfort_str)}</td></tr>
                  <tr><th>先進安全装備（ADAS）</th><td>{html.escape(adas_str)}</td></tr>
                  <tr><th>自動車アセスメント（JNCAP等）</th><td>{ncap_body}</td></tr>
                  <tr><th>エルクテスト</th><td>{km77_html}</td></tr>
                </table>
                """
                car_ld = {
                    "@context": "https://schema.org",
                    "@type": "Car",
                    "name": f"{maker_label} {m_label} {g['grade_name']}",
                    "manufacturer": {"@type": "Organization", "name": maker_label},
                    "model": g["model_code"],
                    "url": f"{base_url}/{maker}/{m_slug}/{g_slug}/",
                }
                if g["sales_start_ym"]:
                    car_ld["vehicleModelDate"] = g["sales_start_ym"]
                if g["fuel_type"]:
                    car_ld["fuelType"] = g["fuel_type"]
                if g["transmission"]:
                    car_ld["vehicleTransmission"] = g["transmission"]
                if g["drive_type"]:
                    car_ld["driveWheelConfiguration"] = g["drive_type"]
                if m_og_img:
                    car_ld["image"] = m_og_img

                write_html(
                    out_dir,
                    f"{maker}/{m_slug}/{g_slug}/index.html",
                    render_page(
                        title=f"{maker_label} {m_label} {g['grade_name']} ({g['model_code']})",
                        description=f"{maker_label} {m_label} {g['grade_name']}（型式 {g['model_code']}）のスペック諸元",
                        base_path=base_path,
                        breadcrumbs=[
                            ("トップ", f"{base_path}/"),
                            (maker_label, f"{base_path}/{maker}/"),
                            (m_label, f"{base_path}/{maker}/{m_slug}/"),
                            (g["grade_name"], None),
                        ],
                        body_html=grade_body,
                        canonical_url=f"{base_url}/{maker}/{m_slug}/{g_slug}/",
                        og_image=m_og_img,
                        json_ld=[car_ld],
                    ),
                )
                legacy_slug = extract_grade_slug(g)
                if legacy_slug != g_slug:
                    new_rel = f"../{g_slug}/"
                    new_abs = f"{base_url}/{maker}/{m_slug}/{g_slug}/"
                    redir_html = (
                        f'<!doctype html><html lang="ja"><head><meta charset="utf-8">'
                        f'<meta http-equiv="refresh" content="0; url={html.escape(new_rel)}">'
                        f'<link rel="canonical" href="{html.escape(new_abs)}">'
                        f'<title>移動しました</title></head>'
                        f'<body><p><a href="{html.escape(new_rel)}">{html.escape(maker_label)} {html.escape(m_label)} {html.escape(g["grade_name"])}</a> へ移動しました。</p></body></html>'
                    )
                    write_html(out_dir, f"{maker}/{m_slug}/{legacy_slug}/index.html", redir_html)

            sorted_gens = sorted(
                gen_groups.keys(),
                key=lambda k: (
                    min((x["sales_start_ym"] or "9999-99") for x in gen_groups[k]),
                    k,
                ),
            )
            gen_nav_items = []
            gen_sections = []
            for idx, gen_key in enumerate(sorted_gens, start=1):
                g_list = gen_groups[gen_key]
                yms = sorted(x["sales_start_ym"] for x in g_list if x["sales_start_ym"])
                period = f"{yms[0]} 〜 {yms[-1]}" if yms and yms[0] != yms[-1] else (yms[0] if yms else "時期不明")
                if gen_key == "__other__":
                    gen_label = f"その他 ({period})" if len(sorted_gens) > 1 else f"全グレード ({period})"
                    sec_id = "gen-other"
                else:
                    gen_label = f"第{idx}世代 ({gen_key} / {period})"
                    sec_id = f"gen-{slugify(gen_key, gen_key)}"
                gen_nav_items.append(
                    f'<a class="hot-tag" href="#{html.escape(sec_id)}">{html.escape(gen_label)}（{len(g_list)}件）</a>'
                )
                gen_sections.append(
                    f'<section class="generation-group" id="{html.escape(sec_id)}">'
                    f"<h2>{html.escape(gen_label)} — {len(g_list)} 件</h2>"
                    f'<div class="table-wrap"><table class="sortable">'
                    f'<thead><tr><th data-sort="str">グレード</th><th data-sort="str">型式</th><th data-sort="str">発売年月</th><th data-sort="num">排気量</th><th data-sort="str">駆動</th><th data-sort="str">ミッション</th></tr></thead>'
                    f"<tbody>{''.join(gen_rows_html[gen_key])}</tbody>"
                    f"</table></div></section>"
                )

            gen_nav_html = (
                f'<nav class="gen-nav" aria-label="世代別ジャンプ">{" ".join(gen_nav_items)}</nav>'
                if len(sorted_gens) > 1
                else ""
            )
            model_body = f"""
            <h1>{html.escape(maker_label)} {html.escape(m_label)} グレード一覧（{len(m_grades)} 件）</h1>
            {m_photo_html}
            {gen_nav_html}
            <div class="filter-bar"><input id="grade-filter" type="search" placeholder="表内を絞り込み（例: 4WD / MT / 1.6）"></div>
            {''.join(gen_sections)}
            """
            write_html(
                out_dir,
                f"{maker}/{m_slug}/index.html",
                render_page(
                    title=f"{maker_label} {m_label} グレード一覧",
                    description=f"{maker_label} {m_label} の全グレード・型式一覧",
                    base_path=base_path,
                    breadcrumbs=[
                        ("トップ", f"{base_path}/"),
                        (maker_label, f"{base_path}/{maker}/"),
                        (m_label, None),
                    ],
                    body_html=model_body,
                    canonical_url=f"{base_url}/{maker}/{m_slug}/",
                    og_image=m_og_img,
                    extra_scripts=f'<script src="{html.escape(base_path)}/assets/table-tools.js" defer></script>',
                ),
            )

        # 3B. メーカー/型式ページ
        for code in codes_for_maker:
            c_grades = by_maker_code[(maker, code)]
            code_slug = slugify(code, code)
            sitemap_urls.append(f"/{maker}/code/{code_slug}/")
            search_items.append(
                {"t": f"{maker_label} {code}", "s": f"型式 ({len(c_grades)}グレード)", "p": f"/{maker}/code/{code_slug}/"}
            )

            c_rows = []
            for g in c_grades:
                g_url = f"{base_path}/{maker}/{g['_model_slug']}/{g['_grade_slug']}/"
                m_lbl = model_labels.get(g["_model_slug"], g["_model_slug"])
                c_rows.append(
                    f"<tr>"
                    f'<td><a href="{html.escape(g_url)}">{html.escape(g["grade_name"])}</a></td>'
                    f"<td>{html.escape(m_lbl)}</td>"
                    f"<td>{html.escape(g['sales_start_ym'] or '-')}</td>"
                    f"<td>{html.escape(fmt_val(g['displacement_cc'], 'cc'))}</td>"
                    f"<td>{html.escape(fmt_val(g['drive_type']))}</td>"
                    f"<td>{html.escape(fmt_val(g['transmission']))}</td>"
                    f"</tr>"
                )
            code_body = f"""
            <h1>{html.escape(maker_label)} 型式 {html.escape(code)}（{len(c_grades)} グレード）</h1>
            <div class="filter-bar"><input id="grade-filter" type="search" placeholder="表内を絞り込み（例: 4WD / MT / 1.6）"></div>
            <div class="table-wrap"><table class="sortable">
              <thead><tr><th data-sort="str">グレード</th><th data-sort="str">車種</th><th data-sort="str">発売年月</th><th data-sort="num">排気量</th><th data-sort="str">駆動</th><th data-sort="str">ミッション</th></tr></thead>
              <tbody>{''.join(c_rows)}</tbody>
            </table></div>
            """
            write_html(
                out_dir,
                f"{maker}/code/{code_slug}/index.html",
                render_page(
                    title=f"{maker_label} {code} スペック・グレード一覧",
                    description=f"{maker_label} 型式 {code} に該当するグレード一覧",
                    base_path=base_path,
                    breadcrumbs=[
                        ("トップ", f"{base_path}/"),
                        (maker_label, f"{base_path}/{maker}/"),
                        (f"型式 {code}", None),
                    ],
                    body_html=code_body,
                    canonical_url=f"{base_url}/{maker}/code/{code_slug}/",
                    extra_scripts=f'<script src="{html.escape(base_path)}/assets/table-tools.js" defer></script>',
                ),
            )

    # 検索インデックス + サイトマップ出力
    with open(os.path.join(assets_dst, "search-index.json"), "w", encoding="utf-8") as fp:
        json.dump(search_items, fp, ensure_ascii=False, separators=(",", ":"))

    sitemap_files = write_sitemaps(out_dir, base_url, sitemap_urls)
    return {
        "makers": len(by_maker),
        "models": len(by_maker_model),
        "model_codes": len(by_maker_code),
        "grades": len(grades),
        "pages": len(sitemap_urls),
        "sitemaps": len(sitemap_files),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="/cardata/ 静的サイトジェネレーター")
    parser.add_argument(
        "--db",
        default=os.path.expanduser("~/.local/share/car-catalog/catalog.sqlite"),
        help="入力 catalog.sqlite パス",
    )
    parser.add_argument("--out", default="./dist", help="静的ファイル出力先ディレクトリ")
    parser.add_argument("--base-path", default="/cardata", help="公開ベースパス")
    parser.add_argument("--base-url", default="https://200kph.online/cardata", help="サイトマップ用公開URL")
    args = parser.parse_args()

    stats = build_site(
        db_path=args.db,
        out_dir=args.out,
        base_path=args.base_path,
        base_url=args.base_url,
    )
    print(f"build ok: {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
