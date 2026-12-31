import json
import os
import time
from typing import Any, Callable

from pydantic import BaseModel, Field

from pointget.normalizer import CANONICAL_SITES
from pointget.rss_fetcher import FeedEntry

DEFAULT_GEMINI_MODEL = "gemini-flash-latest"

_TRANSIENT_ERROR_MARKERS = (
    "503",
    "429",
    "500",
    "resource_exhausted",
    "unavailable",
    "timeout",
    "timed out",
)


class ExtractedDeal(BaseModel):
    site_name: str
    project_name: str
    points: int


class ExtractionResponse(BaseModel):
    deals: list[ExtractedDeal] = Field(default_factory=list)


def get_gemini_model() -> str:
    """環境変数 GEMINI_MODEL が未設定または空文字の場合は既定モデル名を返す。"""
    return os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL


def format_entries_for_prompt(entries: list[FeedEntry]) -> str:
    """複数のフィード記事をGemini解析用のテキストに整形する。"""
    blocks: list[str] = []
    for idx, entry in enumerate(entries, start=1):
        site_hint = entry.default_site or "指定なし"
        published = entry.published_at.strftime("%Y-%m-%d") if entry.published_at else "不明"
        blocks.append(
            f"--- 記事 {idx} ---\n"
            f"フィード名: {entry.feed_name}\n"
            f"想定サイトヒント: {site_hint}\n"
            f"公開日: {published}\n"
            f"タイトル: {entry.title}\n"
            f"本文抜粋: {entry.summary}\n"
        )
    return "\n".join(blocks)


def build_extraction_prompt(
    entries_text: str,
    known_projects: list[str] | None = None,
) -> str:
    """RSS記事群からポイントサイト案件情報を抽出するためのプロンプトを構築する。"""
    sites_str = ", ".join(CANONICAL_SITES)
    known_list = (known_projects or [])[:80]
    known_section = (
        "、".join(known_list)
        if known_list
        else "（なし）"
    )

    return f"""以下はポイ活ブログ・ニュースのRSS記事です。
記事内から「特定ポイントサイト経由の案件（広告）における定額獲得ポイント」をすべて抽出し、指定のJSON形式で返してください。

【既定ポイントサイト名リスト（site_name）】
必ず以下のいずれかの表記をそのまま使用してください。英語表記や表記ゆれは最も近い正規名に変換してください。リスト外のサイトは除外してください。
[{sites_str}]

【1pt = 1円相当への換算ルール（points）】
points には必ず「1pt = 1円相当」に換算した整数値（カンマや単位なし）を入れてください。
- モッピー / ハピタス / ポイントタウン / A8ネット / ワラウ / ニフティポイントクラブ: 1pt = 1円（そのまま）
- ポイントインカム: 10pt = 1円（例: 100,000pt → 10000）
- ちょびリッチ: 2pt = 1円（例: 20,000pt → 10000）
- ECナビ: 10pt = 1円（例: 50,000pt → 5000）
- Powl: 10pt = 1円（例: 80,000pt → 8000）
- アメフリ: 10pt = 1円（例: 100,000pt → 10000）
記事内で「〇〇円相当」と明記されている場合は、その円数（整数）をそのまま使ってください。

【除外ルール（必ず守ること）】
- 友達紹介・新規入会・登録キャンペーンの特典ポイントは除外する
- クレジットカード会社等の公式キャンペーン特典を合算した総額は除外し、ポイントサイト経由の獲得分のみ抽出する（分離できない場合は除外）
- 「〇〇%還元」など定率のみの案件は除外する
- サイト名または案件名または獲得ポイント数が曖昧・不明な場合は除外する
- 該当する案件が1件もない場合は {{"deals": []}} を返す

【既存案件名（表記を揃えるための参考）】
{known_section}

【解析対象記事】
{entries_text}

【出力JSONフォーマット】
{{
    "deals": [
        {{
            "site_name": "既定ポイントサイト名リストのいずれか",
            "project_name": "簡潔な案件名・サービス名（例: 楽天カード、Olive、三菱UFJ銀行、SBI証券）",
            "points": 10000
        }}
    ]
}}
"""


def parse_gemini_response_text(raw_text: str) -> list[dict[str, Any]]:
    """Gemini応答JSONテキストから案件 dict のリストを取り出す。"""
    if not raw_text or not raw_text.strip():
        return []

    data = json.loads(raw_text)
    if isinstance(data, dict):
        if isinstance(data.get("deals"), list):
            return [item for item in data["deals"] if isinstance(item, dict)]
        if "site_name" in data and "project_name" in data:
            return [data]
        return []
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _is_transient_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _TRANSIENT_ERROR_MARKERS)


def extract_deals_from_entries(
    entries: list[FeedEntry],
    known_projects: list[str] | None = None,
    api_key: str | None = None,
    model: str | None = None,
    client: Any = None,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """
    FeedEntry のバッチを Gemini API で解析し、抽出された案件候補リストを返す。
    一時エラー（503/429等）は指数バックオフでリトライし、解消しない場合は例外を送出する。
    """
    if not entries:
        return []

    if client is None:
        from google import genai

        resolved_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY")
        if not resolved_key:
            raise ValueError("GEMINI_API_KEY が設定されていません。")
        client = genai.Client(api_key=resolved_key)

    from google.genai import types

    resolved_model = model or get_gemini_model()
    prompt = build_extraction_prompt(
        format_entries_for_prompt(entries),
        known_projects=known_projects,
    )
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=ExtractionResponse,
        temperature=0.1,
    )

    last_error: Exception | None = None
    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=resolved_model,
                contents=prompt,
                config=config,
            )
            raw_text = response.text or ""
            return parse_gemini_response_text(raw_text)
        except Exception as e:
            last_error = e
            if _is_transient_error(e) and attempt < max_retries - 1:
                is_rate_limit = "429" in str(e) or "resource_exhausted" in str(e).lower()
                wait_seconds = (3 * (2 ** attempt)) if is_rate_limit else (2 ** attempt)
                print(
                    f"⚠️ Gemini API一時エラーを検知。{wait_seconds}秒後に再試行します "
                    f"({attempt + 1}/{max_retries}): {e}"
                )
                sleep_fn(wait_seconds)
            else:
                raise

    if last_error is not None:
        raise last_error
    return []
