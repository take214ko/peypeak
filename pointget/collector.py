import argparse
import json
import os
import sys
import tempfile
import time
from typing import Any, Callable

from dotenv import load_dotenv

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from pointget.data_store import (
    ROOT_DATA_JSON,
    load_and_normalize_data,
    merge_candidates,
    now_jst_str,
    save_data,
)
from pointget.gemini_extractor import extract_deals_from_entries
from pointget.rss_fetcher import FeedEntry, fetch_feed, is_relevant_entry

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_FEEDS_PATH = os.path.join(BASE_DIR, "feeds.json")
DEFAULT_STATE_PATH = os.path.join(BASE_DIR, "processed_entries.json")

DEFAULT_SETTINGS: dict[str, Any] = {
    "max_items_per_feed": 15,
    "max_age_days": 14,
    "max_entries_per_run": 25,
    "batch_size": 5,
    "request_timeout_seconds": 15,
    "feed_delay_seconds": 1.0,
    "api_delay_seconds": 2.0,
    "min_points": 100,
    "max_points": 500000,
}


def load_feeds_config(path: str = DEFAULT_FEEDS_PATH) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """feeds.json を読み込み、(settings, feeds) を返す。"""
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    if not isinstance(raw, dict):
        raise ValueError(f"feeds.json のルート要素はオブジェクトである必要があります: {path}")

    settings = dict(DEFAULT_SETTINGS)
    if isinstance(raw.get("settings"), dict):
        settings.update(raw["settings"])

    feeds = raw.get("feeds", [])
    if not isinstance(feeds, list):
        raise ValueError(f"feeds.json の feeds はリストである必要があります: {path}")

    return settings, [item for item in feeds if isinstance(item, dict)]


def load_processed_entries(path: str = DEFAULT_STATE_PATH) -> list[str]:
    """既処理エントリIDリストを読み込む。"""
    if not os.path.exists(path):
        return []

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"⚠️ 既処理エントリ一覧の読み込みに失敗しました ({path}): {e}")
        return []

    if isinstance(data, list):
        return [str(item) for item in data if item]
    return []


def save_processed_entries(
    entries: list[str],
    path: str = DEFAULT_STATE_PATH,
    max_keep: int = 2000,
) -> None:
    """重複除去・順序保持・件数上限適用の上でアトミック保存する。"""
    deduped: list[str] = []
    seen: set[str] = set()
    for item in entries:
        key = str(item)
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(key)

    if max_keep > 0 and len(deduped) > max_keep:
        deduped = deduped[-max_keep:]

    abs_path = os.path.abspath(path)
    target_dir = os.path.dirname(abs_path)
    os.makedirs(target_dir, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(prefix=".processed_", suffix=".tmp", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(deduped, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def run_collection(
    feeds_path: str = DEFAULT_FEEDS_PATH,
    data_path: str = ROOT_DATA_JSON,
    state_path: str = DEFAULT_STATE_PATH,
    dry_run: bool = False,
    normalize_only: bool = False,
    api_key: str | None = None,
    now_str: str | None = None,
    fetch_fn: Callable[..., list[FeedEntry]] = fetch_feed,
    extract_fn: Callable[..., list[dict[str, Any]]] = extract_deals_from_entries,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """RSS自動収集パイプラインのメイン処理。"""
    records, normalized_changed = load_and_normalize_data(data_path)
    print(f"📂 既存データ読込完了: {len(records)}件 (正規化差分: {'あり' if normalized_changed else 'なし'})")

    if normalize_only:
        if normalized_changed and not dry_run:
            save_data(records, data_path)
            print(f"💾 data.json を正規化して保存しました: {data_path}")
        elif normalized_changed and dry_run:
            print("ℹ️ dry-run のため data.json は書き込みません。")
        else:
            print("ℹ️ 正規化による変更はありませんでした。")
        return {
            "exit_code": 0,
            "normalized_changed": normalized_changed,
            "fetched_entries": 0,
            "relevant_entries": 0,
            "processed_entries": 0,
            "failed_batches": 0,
            "added": [],
            "updated": [],
            "unchanged": 0,
            "skipped": 0,
            "data_saved": bool(normalized_changed and not dry_run),
        }

    resolved_api_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY")
    if not resolved_api_key and not dry_run:
        print("❌ エラー: GEMINI_API_KEY が設定されていません。環境変数または GitHub Secrets を設定してください。")
        return {
            "exit_code": 1,
            "normalized_changed": normalized_changed,
            "fetched_entries": 0,
            "relevant_entries": 0,
            "processed_entries": 0,
            "failed_batches": 0,
            "added": [],
            "updated": [],
            "unchanged": 0,
            "skipped": 0,
            "data_saved": False,
        }

    settings, feeds = load_feeds_config(feeds_path)
    enabled_feeds = [f for f in feeds if f.get("enabled", True)]
    print(f"🌐 有効フィード数: {len(enabled_feeds)} / {len(feeds)}")

    processed_list = load_processed_entries(state_path)
    processed_set = set(processed_list)
    seen_in_run: set[str] = set()

    max_items = int(settings["max_items_per_feed"])
    max_age_days = int(settings["max_age_days"])
    max_entries_per_run = int(settings["max_entries_per_run"])
    batch_size = max(1, int(settings["batch_size"]))
    timeout = int(settings["request_timeout_seconds"])
    feed_delay = float(settings["feed_delay_seconds"])
    api_delay = float(settings["api_delay_seconds"])
    min_points = int(settings["min_points"])
    max_points = int(settings["max_points"])

    fetched_count = 0
    relevant_entries: list[FeedEntry] = []

    for idx, feed_cfg in enumerate(enabled_feeds):
        feed_name = feed_cfg.get("name", feed_cfg.get("url", "unknown"))
        entries = fetch_fn(
            feed_cfg,
            timeout=timeout,
            max_items=max_items,
            max_age_days=max_age_days,
        )
        fetched_count += len(entries)
        print(f"  ├─ {feed_name}: {len(entries)}件取得")

        for entry in entries:
            if entry.entry_id in processed_set or entry.entry_id in seen_in_run:
                continue
            seen_in_run.add(entry.entry_id)
            if is_relevant_entry(entry):
                relevant_entries.append(entry)

        if idx < len(enabled_feeds) - 1 and feed_delay > 0:
            sleep_fn(feed_delay)

    if max_entries_per_run > 0 and len(relevant_entries) > max_entries_per_run:
        print(f"ℹ️ 1回の上限 ({max_entries_per_run}件) を超えたため先頭分のみ処理します（対象: {len(relevant_entries)}件）")
        relevant_entries = relevant_entries[:max_entries_per_run]

    print(f"🔎 抽出対象記事数（事前フィルタ後）: {len(relevant_entries)}件")

    if not resolved_api_key and dry_run:
        print("ℹ️ dry-run かつ GEMINI_API_KEY 未設定のため、Gemini抽出をスキップします。")
        for entry in relevant_entries:
            print(f"  - [{entry.feed_name}] {entry.title}")
        return {
            "exit_code": 0,
            "normalized_changed": normalized_changed,
            "fetched_entries": fetched_count,
            "relevant_entries": len(relevant_entries),
            "processed_entries": 0,
            "failed_batches": 0,
            "added": [],
            "updated": [],
            "unchanged": 0,
            "skipped": 0,
            "data_saved": False,
        }

    known_projects = sorted({str(r["project_name"]) for r in records if r.get("project_name")})
    candidates: list[dict[str, Any]] = []
    newly_processed: list[str] = []
    failed_batches = 0

    total_batches = (len(relevant_entries) + batch_size - 1) // batch_size if relevant_entries else 0
    for batch_idx in range(total_batches):
        start = batch_idx * batch_size
        batch = relevant_entries[start : start + batch_size]
        print(f"🤖 Gemini解析バッチ {batch_idx + 1}/{total_batches} ({len(batch)}件)")

        try:
            extracted = extract_fn(
                batch,
                known_projects=known_projects,
                api_key=resolved_api_key,
                sleep_fn=sleep_fn,
            )
            candidates.extend(extracted)
            newly_processed.extend(entry.entry_id for entry in batch)
            print(f"  └─ 抽出候補: {len(extracted)}件")
        except Exception as e:
            failed_batches += 1
            print(f"  └─ ❌ バッチ解析失敗（該当記事は未処理のまま次回再試行）: {e}")

        if batch_idx < total_batches - 1 and api_delay > 0:
            sleep_fn(api_delay)

    timestamp = now_str or now_jst_str()
    merge_result = merge_candidates(
        records,
        candidates,
        now_str=timestamp,
        min_points=min_points,
        max_points=max_points,
    )

    print(
        "📊 マージ結果: "
        f"新規 {len(merge_result['added'])}件 / "
        f"最高値更新 {len(merge_result['updated'])}件 / "
        f"記録維持 {merge_result['unchanged']}件 / "
        f"スキップ {merge_result['skipped']}件"
    )
    for item in merge_result["added"]:
        print(f"  ✨ 新規: {item['site_name']} / {item['project_name']} = {item['highest_points']}pt")
    for item in merge_result["updated"]:
        print(
            f"  🚀 更新: {item['site_name']} / {item['project_name']} "
            f"{item['old_points']}pt -> {item['new_points']}pt"
        )

    data_saved = False
    if dry_run:
        print("ℹ️ dry-run のため data.json および processed_entries.json は保存しません。")
    else:
        if normalized_changed or merge_result["changed"]:
            save_data(merge_result["records"], data_path)
            data_saved = True
            print(f"💾 data.json を更新しました: {data_path}")
        if newly_processed:
            save_processed_entries(processed_list + newly_processed, state_path)
            print(f"🔖 既処理状態を更新しました (+{len(newly_processed)}件): {state_path}")

    return {
        "exit_code": 0,
        "normalized_changed": normalized_changed,
        "fetched_entries": fetched_count,
        "relevant_entries": len(relevant_entries),
        "processed_entries": len(newly_processed),
        "failed_batches": failed_batches,
        "added": merge_result["added"],
        "updated": merge_result["updated"],
        "unchanged": merge_result["unchanged"],
        "skipped": merge_result["skipped"],
        "data_saved": data_saved,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="PeyPeak RSS自動収集コレクター")
    parser.add_argument("--feeds", default=DEFAULT_FEEDS_PATH, help="feeds.json のパス")
    parser.add_argument("--data", default=ROOT_DATA_JSON, help="data.json のパス")
    parser.add_argument("--state", default=DEFAULT_STATE_PATH, help="processed_entries.json のパス")
    parser.add_argument("--dry-run", action="store_true", help="ファイルを書き換えずに実行する")
    parser.add_argument(
        "--normalize-only",
        action="store_true",
        help="RSS取得やGemini解析を行わず data.json の正規化のみ実行する",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)
    result = run_collection(
        feeds_path=args.feeds,
        data_path=args.data,
        state_path=args.state,
        dry_run=args.dry_run,
        normalize_only=args.normalize_only,
    )
    return int(result["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
