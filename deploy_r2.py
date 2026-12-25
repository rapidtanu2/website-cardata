#!/usr/bin/env python3
"""dist/ 以下の静的ファイルを SHA-256 ハッシュ比較し、差分だけを Cloudflare R2 へアップロードする。

  python3 deploy_r2.py --dist ./dist --dry-run
  python3 deploy_r2.py --dist ./dist --remote r2_cardata:cardata-public/cardata --max-files 20000
"""
import argparse
import datetime as dt
import hashlib
import os
import sqlite3
import subprocess
import sys

JST = dt.timezone(dt.timedelta(hours=9))
DEFAULT_STATE_DB = os.path.expanduser("~/.local/share/car-catalog/deploy_r2.sqlite")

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


def upload_via_rclone(abs_path: str, remote_dest: str) -> None:
    """rclone copyto で単一ファイルを R2 へアップロードする。"""
    subprocess.run(
        ["rclone", "copyto", abs_path, remote_dest],
        check=True,
        capture_output=True,
        text=True,
    )


def deploy(
    *,
    dist_dir: str,
    state_db: str = DEFAULT_STATE_DB,
    remote_prefix: str = "r2_cardata:cardata-public/cardata",
    max_files: int = 0,
    dry_run: bool = False,
    uploader=upload_via_rclone,
) -> dict[str, int]:
    """差分ファイルを R2 へアップロードし、状態 DB を更新する。"""
    conn = open_state_db(state_db)
    try:
        to_upload, skipped = collect_diff(conn, dist_dir)
        target = to_upload[:max_files] if max_files > 0 else to_upload
        uploaded = 0

        if not dry_run:
            prefix = remote_prefix.rstrip("/")
            for rel_path, abs_path, digest in target:
                uploader(abs_path, f"{prefix}/{rel_path}")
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
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="ハッシュ差分による R2 静的ファイルアップロード")
    parser.add_argument("--dist", default="./dist", help="静的ファイルディレクトリ")
    parser.add_argument("--state-db", default=DEFAULT_STATE_DB, help="アップロード済み管理 SQLite パス")
    parser.add_argument("--remote", default="r2_cardata:cardata-public/cardata", help="rclone 出力先プレフィックス")
    parser.add_argument("--max-files", type=int, default=0, help="1回のアップロード上限ファイル数（0=無制限）")
    parser.add_argument("--dry-run", action="store_true", help="アップロードせず差分件数のみ表示")
    args = parser.parse_args()

    res = deploy(
        dist_dir=args.dist,
        state_db=args.state_db,
        remote_prefix=args.remote,
        max_files=args.max_files,
        dry_run=args.dry_run,
    )
    print(f"deploy {'(dry-run) ' if args.dry_run else ''}ok: {res}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
