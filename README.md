# website-cardata

`https://200kph.online/cardata/` 向けの完全静的自動車スペックサイト生成・Cloudflare R2 配信リポジトリ。

## 構成

- `build_site.py`: `catalog.sqlite` から完全静的 HTML・分割検索インデックス・サイトマップを生成
  - `メーカー/` → `メーカー/車種/` → `メーカー/車種/<spec_id>/`
  - `メーカー/code/<型式>/`
  - `assets/search-index.json`（フリーワード検索用）
  - `sitemap_index.xml` ＋ `sitemap-*.xml`（45,000 URL ごとに自動分割）
- `deploy_r2.py`: SHA-256 ハッシュ比較により、変更があったファイルだけを Cloudflare R2 へアップロード（Class A 回数を抑制）
- `assets/`: 外部 CSS（`style.css`）・検索スクリプト（`search.js`）

## 実行例

```bash
# 静的サイト生成
python3 build_site.py --db ~/.local/share/car-catalog/catalog.sqlite --out ./dist

# 差分確認（dry-run）と R2 アップロード（要 ~/.config/rnd/r2_cardata.json）
python3 deploy_r2.py --dist ./dist --dry-run
python3 deploy_r2.py --dist ./dist --prefix cardata

# テスト
python3 -m unittest discover -s tests -v
```

## `rnd-amd1` での定期配信（cron）

正本は [cardata-deploy.cron](cardata-deploy.cron)（1日2回 04:30 / 12:30 にビルド＆ハッシュ差分アップロード）。

```bash
sudo install -m 644 -o root -g root ~/src/rapidtanu2/website-cardata/cardata-deploy.cron /etc/cron.d/cardata-deploy
```

## Cloudflare 側の設定メモ（R2 静的配信）

- R2 バケットのカスタムドメインを `200kph.online` に接続し、Transform Rules（URL Rewrite）で `*/` 末尾パスへ `index.html` を補完する。
