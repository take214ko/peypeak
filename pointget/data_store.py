import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Any

from pointget.normalizer import DEFAULT_ALIASES_PATH, normalize_record

ROOT_DATA_JSON = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data.json")
)
JST = timezone(timedelta(hours=9))


def now_jst_str() -> str:
    """現在時刻（JST）を 'YYYY-MM-DD HH:MM:SS' 形式で返す。"""
    return datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")


def sort_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    updated_at DESC, highest_points DESC, site_name ASC, project_name ASC
    の決定的な順序でレコードを並び替える。
    """
    by_asc = sorted(
        records,
        key=lambda r: (
            str(r.get("site_name", "")),
            str(r.get("project_name", "")),
        ),
    )
    by_points_desc = sorted(
        by_asc,
        key=lambda r: int(r.get("highest_points", 0)),
        reverse=True,
    )
    by_updated_desc = sorted(
        by_points_desc,
        key=lambda r: str(r.get("updated_at", "")),
        reverse=True,
    )
    return by_updated_desc


def _deduplicate_and_normalize(
    raw_records: list[Any],
    aliases_path: str = DEFAULT_ALIASES_PATH,
) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}

    for raw in raw_records:
        if not isinstance(raw, dict):
            continue

        points_value = raw.get("highest_points", raw.get("points"))
        normalized = normalize_record(
            raw.get("site_name"),
            raw.get("project_name"),
            points_value,
            min_points=0,
            max_points=1_000_000,
            aliases_path=aliases_path,
        )
        if normalized is None:
            continue

        updated_at = str(raw.get("updated_at") or "").strip()
        key = (normalized["site_name"], normalized["project_name"])
        new_entry = {
            "site_name": normalized["site_name"],
            "project_name": normalized["project_name"],
            "highest_points": normalized["points"],
            "updated_at": updated_at,
        }

        existing = merged.get(key)
        if existing is None:
            merged[key] = new_entry
            continue

        if new_entry["highest_points"] > existing["highest_points"]:
            merged[key] = new_entry
        elif (
            new_entry["highest_points"] == existing["highest_points"]
            and new_entry["updated_at"] > existing["updated_at"]
        ):
            merged[key] = new_entry

    return sort_records(list(merged.values()))


def load_and_normalize_data(
    json_path: str = ROOT_DATA_JSON,
    aliases_path: str = DEFAULT_ALIASES_PATH,
) -> tuple[list[dict[str, Any]], bool]:
    """
    data.json を読み込み、表記ゆれ正規化・重複統合・決定的ソートを行う。
    戻り値: (records, was_modified)
    """
    if not os.path.exists(json_path):
        return [], False

    with open(json_path, "r", encoding="utf-8") as f:
        raw_data = json.load(f)

    if not isinstance(raw_data, list):
        raise ValueError(f"data.json のルート要素はリストである必要があります: {json_path}")

    normalized_records = _deduplicate_and_normalize(raw_data, aliases_path=aliases_path)
    was_modified = normalized_records != raw_data
    return normalized_records, was_modified


def merge_candidates(
    existing_records: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    now_str: str | None = None,
    min_points: int = 100,
    max_points: int = 500_000,
    aliases_path: str = DEFAULT_ALIASES_PATH,
) -> dict[str, Any]:
    """
    既存レコードに候補案件をマージする。
    - 新規 (site_name, project_name) は updated_at=now_str で追加
    - 既存キーは highest_points を上回った場合のみ highest_points と updated_at を更新
    """
    timestamp = now_str or now_jst_str()
    records_by_key: dict[tuple[str, str], dict[str, Any]] = {
        (str(r["site_name"]), str(r["project_name"])): {
            "site_name": str(r["site_name"]),
            "project_name": str(r["project_name"]),
            "highest_points": int(r["highest_points"]),
            "updated_at": str(r.get("updated_at") or ""),
        }
        for r in existing_records
    }

    added: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    unchanged = 0
    skipped = 0

    for candidate in candidates:
        if not isinstance(candidate, dict):
            skipped += 1
            continue

        normalized = normalize_record(
            candidate.get("site_name"),
            candidate.get("project_name"),
            candidate.get("points", candidate.get("highest_points")),
            min_points=min_points,
            max_points=max_points,
            aliases_path=aliases_path,
        )
        if normalized is None:
            skipped += 1
            continue

        key = (normalized["site_name"], normalized["project_name"])
        new_points = normalized["points"]
        existing = records_by_key.get(key)

        if existing is None:
            new_record = {
                "site_name": key[0],
                "project_name": key[1],
                "highest_points": new_points,
                "updated_at": timestamp,
            }
            records_by_key[key] = new_record
            added.append(dict(new_record))
        elif new_points > existing["highest_points"]:
            old_points = existing["highest_points"]
            existing["highest_points"] = new_points
            existing["updated_at"] = timestamp
            updated.append(
                {
                    "site_name": key[0],
                    "project_name": key[1],
                    "old_points": old_points,
                    "new_points": new_points,
                    "updated_at": timestamp,
                }
            )
        else:
            unchanged += 1

    sorted_records = sort_records(list(records_by_key.values()))
    return {
        "records": sorted_records,
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
        "skipped": skipped,
        "changed": bool(added or updated),
    }


def save_data(
    records: list[dict[str, Any]],
    json_path: str = ROOT_DATA_JSON,
) -> None:
    """同一ディレクトリの一時ファイル経由で data.json をアトミックに保存する。"""
    abs_path = os.path.abspath(json_path)
    target_dir = os.path.dirname(abs_path)
    os.makedirs(target_dir, exist_ok=True)

    sorted_records = sort_records(records)
    fd, tmp_path = tempfile.mkstemp(prefix=".data_", suffix=".tmp", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(sorted_records, f, ensure_ascii=False, indent=4)
            f.write("\n")
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
