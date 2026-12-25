#!/usr/bin/env python3
"""dist/ 以下の静的ファイルを SHA-256 ハッシュ比較し、差分だけを Cloudflare R2 REST API へアップロードする。

  python3 deploy_r2.py --dist ./dist --dry-run
  python3 deploy_r2.py --dist ./dist --prefix cardata --config ~/.config/rnd/r2_cardata.json
"""
import argparse
import datetime as dt
import hashlib
import http.client
import json
import mimetypes
import os
import sqlite3
import urllib.parse

JST = dt.timezone(dt.timedelta(hours=9))
DEFAULT_STATE_DB = os.path.expanduser("~/.local/share/car-catalog/deploy_r2.sqlite")
DEFAULT_CONFIG_PATH = os.path.expanduser(
    os.environ.get("CARDATA_R2_CONFIG", "~/.config/rnd/r2_cardata.json")
)

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".webp": "image/webp",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS uploaded_files (
  rel_path TEXT PRIMARY KEY,
  sha256 TEXT NOT NULL,
  uploaded_at TEXT NOT NULL
) WITHOUT ROWID;
"""


def now_iso() -> str:
    return dt.datetime.now(JST).isoformat(timespec="seconds")


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        while chunk := fp.read(65536):
            h.update(chunk)
    return h.hexdigest()


def guess_content_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in CONTENT_TYPES:
        return CONTENT_TYPES[ext]
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"


def open_state_db(db_path: str = DEFAULT_STATE_DB) -> sqlite3.Connection:
    if db_path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def collect_diff(conn: sqlite3.Connection, dist_dir: str) -> tuple[list[tuple[str, str, str]], int]:
    """dist_dir を走査し、(rel_path, abs_path, sha256) の要アップロード一覧とスキップ件数を返す。"""
    existing = {
        str(r["rel_path"]): str(r["sha256"])
        for r in conn.execute("SELECT rel_path, sha256 FROM uploaded_files")
    }
    to_upload: list[tuple[str, str, str]] = []
    skipped = 0

    for root, _, files in os.walk(dist_dir):
        for fname in sorted(files):
            abs_path = os.path.join(root, fname)
            rel_path = os.path.relpath(abs_path, dist_dir).replace(os.sep, "/")
            digest = file_sha256(abs_path)
            if existing.get(rel_path) == digest:
                skipped += 1
                continue
            to_upload.append((rel_path, abs_path, digest))

    to_upload.sort(key=lambda x: x[0])
    return to_upload, skipped


class R2RestUploader:
    """Cloudflare R2 REST API を Keep-Alive で再利用し高速に PUT するアップローダー。"""

    def __init__(self, account_id: str, bucket: str, api_token: str):
        self.account_id = account_id
        self.bucket = bucket
        self.api_token = api_token
        self._conn: http.client.HTTPSConnection | None = None

    def _get_conn(self) -> http.client.HTTPSConnection:
        if self._conn is None:
            self._conn = http.client.HTTPSConnection("api.cloudflare.com", timeout=60)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __call__(self, abs_path: str, object_key: str) -> None:
        key_quoted = urllib.parse.quote(object_key.lstrip("/"), safe="/-_.~")
        api_path = f"/client/v4/accounts/{self.account_id}/r2/buckets/{self.bucket}/objects/{key_quoted}"
        with open(abs_path, "rb") as fp:
            data = fp.read()
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": guess_content_type(abs_path),
            "Content-Length": str(len(data)),
        }
        for attempt in range(3):
            try:
                conn = self._get_conn()
                conn.request("PUT", api_path, body=data, headers=headers)
                resp = conn.getresponse()
                body = resp.read()
                if resp.status >= 400:
                    raise RuntimeError(f"R2 PUT failed ({resp.status}) {object_key}: {body.decode('utf-8', 'replace')[:200]}")
                return
            except (http.client.HTTPException, OSError):
                self.close()
                if attempt == 2:
                    raise


def load_r2_config(config_path: str = DEFAULT_CONFIG_PATH) -> dict:
    with open(config_path, encoding="utf-8") as fp:
        return json.load(fp)


def deploy(
    *,
    dist_dir: str,
    state_db: str = DEFAULT_STATE_DB,
    object_prefix: str = "cardata",
    max_files: int = 0,
    dry_run: bool = False,
    uploader=None,
    config_path: str = DEFAULT_CONFIG_PATH,
) -> dict[str, int]:
    """差分ファイルを R2 へアップロードし、状態 DB を更新する。"""
    conn = open_state_db(state_db)
    owned_uploader = None
    try:
        to_upload, skipped = collect_diff(conn, dist_dir)
        target = to_upload[:max_files] if max_files > 0 else to_upload
        uploaded = 0

        if not dry_run and target:
            if uploader is None:
                cfg = load_r2_config(config_path)
                owned_uploader = R2RestUploader(
                    cfg["account_id"], cfg["bucket"], cfg["api_token"]
                )
                uploader = owned_uploader

            prefix = object_prefix.strip("/")
            for rel_path, abs_path, digest in target:
                key = f"{prefix}/{rel_path}" if prefix else rel_path
                uploader(abs_path, key)
                conn.execute(
                    """
                    INSERT INTO uploaded_files (rel_path, sha256, uploaded_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT (rel_path) DO UPDATE SET
                      sha256 = excluded.sha256,
                      uploaded_at = excluded.uploaded_at
                    """,
                    (rel_path, digest, now_iso()),
                )
                uploaded += 1
                if uploaded % 100 == 0:
                    conn.commit()
            conn.commit()

        return {
            "pending_diff": len(to_upload),
            "target": len(target),
            "uploaded": uploaded,
            "skipped": skipped,
        }
    finally:
        if owned_uploader is not None:
            owned_uploader.close()
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="ハッシュ差分による R2 静的ファイルアップロード")
    parser.add_argument("--dist", default="./dist", help="静的ファイルディレクトリ")
    parser.add_argument("--state-db", default=DEFAULT_STATE_DB, help="アップロード済み管理 SQLite パス")
    parser.add_argument("--prefix", default="cardata", help="R2 バケット内の出力プレフィックス")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="R2 API 設定 JSON パス")
    parser.add_argument("--max-files", type=int, default=0, help="1回のアップロード上限ファイル数（0=無制限）")
    parser.add_argument("--dry-run", action="store_true", help="アップロードせず差分件数のみ表示")
    args = parser.parse_args()

    res = deploy(
        dist_dir=args.dist,
        state_db=args.state_db,
        object_prefix=args.prefix,
        max_files=args.max_files,
        dry_run=args.dry_run,
        config_path=args.config,
    )
    print(f"deploy {'(dry-run) ' if args.dry_run else ''}ok: {res}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
