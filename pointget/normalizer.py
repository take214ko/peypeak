import json
import os
import re
import unicodedata
from typing import Any

CANONICAL_SITES: list[str] = [
    "モッピー",
    "ハピタス",
    "ちょびリッチ",
    "ポイントインカム",
    "ポイントタウン",
    "A8ネット",
    "ECナビ",
    "ワラウ",
    "Powl",
    "ニフティポイントクラブ",
    "アメフリ",
]

# 1円あたりのポイント数（1pt=1円換算の参考レート）
SITE_EXCHANGE_RATES: dict[str, int] = {
    "モッピー": 1,
    "ハピタス": 1,
    "ちょびリッチ": 2,
    "ポイントインカム": 10,
    "ポイントタウン": 1,
    "A8ネット": 1,
    "ECナビ": 10,
    "ワラウ": 1,
    "Powl": 10,
    "ニフティポイントクラブ": 1,
    "アメフリ": 10,
}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ALIASES_PATH = os.path.join(BASE_DIR, "aliases.json")

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_LOOKUP_STRIP_RE = re.compile(r"[\s\-‐‑–—―ー−_・･/\\()（）\[\]［］【】「」『』.,、。!！?？:：]+")
_OUTER_BRACKETS = (
    ("【", "】"),
    ("「", "」"),
    ("『", "』"),
)


def _make_lookup_key(value: str) -> str:
    """表記ゆれ吸収用の正規化キーを生成する。"""
    normalized = unicodedata.normalize("NFKC", value).lower()
    normalized = _LOOKUP_STRIP_RE.sub("", normalized)
    return normalized


_RAW_SITE_ALIASES: dict[str, str] = {
    # モッピー
    "モッピー": "モッピー",
    "moppy": "モッピー",
    "もっぴー": "モッピー",
    "ﾓｯﾋﾟｰ": "モッピー",
    # ハピタス
    "ハピタス": "ハピタス",
    "hapitas": "ハピタス",
    "はぴたす": "ハピタス",
    "ﾊﾋﾟﾀｽ": "ハピタス",
    # ちょびリッチ
    "ちょびリッチ": "ちょびリッチ",
    "チョビリッチ": "ちょびリッチ",
    "chobirich": "ちょびリッチ",
    "ちょびりっち": "ちょびリッチ",
    # ポイントインカム
    "ポイントインカム": "ポイントインカム",
    "pointincome": "ポイントインカム",
    "point income": "ポイントインカム",
    "ポイカム": "ポイントインカム",
    "ぽいんといんかむ": "ポイントインカム",
    # ポイントタウン
    "ポイントタウン": "ポイントタウン",
    "pointtown": "ポイントタウン",
    "point town": "ポイントタウン",
    "ぽいんとたうん": "ポイントタウン",
    # A8ネット
    "A8ネット": "A8ネット",
    "A8": "A8ネット",
    "a8net": "A8ネット",
    "a8.net": "A8ネット",
    "エーハチネット": "A8ネット",
    "エーハチ": "A8ネット",
    # ECナビ
    "ECナビ": "ECナビ",
    "ecnavi": "ECナビ",
    "ecなび": "ECナビ",
    "イーシーナビ": "ECナビ",
    # ワラウ
    "ワラウ": "ワラウ",
    "わらう": "ワラウ",
    "warau": "ワラウ",
    # Powl
    "Powl": "Powl",
    "powl": "Powl",
    "ポール": "Powl",
    "ぽーる": "Powl",
    # ニフティポイントクラブ
    "ニフティポイントクラブ": "ニフティポイントクラブ",
    "niftyポイントクラブ": "ニフティポイントクラブ",
    "@niftyポイントクラブ": "ニフティポイントクラブ",
    "ライフメディア": "ニフティポイントクラブ",
    "lifemedia": "ニフティポイントクラブ",
    "ニフポ": "ニフティポイントクラブ",
    # アメフリ
    "アメフリ": "アメフリ",
    "あめふり": "アメフリ",
    "amefri": "アメフリ",
    "i2iポイント": "アメフリ",
}

SITE_ALIASES: dict[str, str] = {
    _make_lookup_key(k): v for k, v in _RAW_SITE_ALIASES.items()
}

_RAW_PROJECT_ALIASES: dict[str, str] = {
    # Olive
    "olive": "Olive",
    "oleive": "Olive",
    "オリーブ": "Olive",
    "oliveアカウント": "Olive",
    "oliveフレキシブルペイ": "Olive",
    "三井住友銀行olive": "Olive",
    # JCB CARD W
    "jcbcardw": "JCB CARD W",
    "jcbカードw": "JCB CARD W",
    # U-NEXT
    "unext": "U-NEXT",
    "ユーネクスト": "U-NEXT",
    # 三菱UFJ銀行
    "ufj銀行": "三菱UFJ銀行",
    "三菱ufj銀行": "三菱UFJ銀行",
    "三菱ufj銀行口座開設": "三菱UFJ銀行",
    # 三井住友カード
    "三井住友カード": "三井住友カード",
    "三井住友カードnl": "三井住友カード",
    "三井住友カードナンバーレス": "三井住友カード",
    "三井住友カードゴールドnl": "三井住友カード ゴールド(NL)",
    "三井住友カードゴールドナンバーレス": "三井住友カード ゴールド(NL)",
    # 楽天系
    "楽天カード": "楽天カード",
    "rakutencard": "楽天カード",
    "楽天証券": "楽天証券",
    "rakutensecurities": "楽天証券",
    "楽天銀行": "楽天銀行",
    "rakutenbank": "楽天銀行",
    # SBI・ネット証券/銀行
    "sbi証券": "SBI証券",
    "sbisec": "SBI証券",
    "住信sbiネット銀行": "住信SBIネット銀行",
    "マネックス証券": "マネックス証券",
    # クレジットカードその他
    "paypayカード": "PayPayカード",
    "ペイペイカード": "PayPayカード",
    "エポスカード": "エポスカード",
    "eposcard": "エポスカード",
    "dカード": "dカード",
    "dcard": "dカード",
    "dカードgold": "dカード GOLD",
    "dカードゴールド": "dカード GOLD",
    "イオンカード": "イオンカード",
    "aeoncard": "イオンカード",
    "メルカード": "メルカード",
    "mercard": "メルカード",
    # 金融・FX
    "smbcモビット": "SMBCモビット",
    "モビット": "SMBCモビット",
    "dmmfx": "DMM FX",
}

PROJECT_ALIASES: dict[str, str] = {
    _make_lookup_key(k): v for k, v in _RAW_PROJECT_ALIASES.items()
}

_RAW_INVALID_PROJECTS: set[str] = {
    "新規登録",
    "新規入会",
    "入会特典",
    "紹介キャンペーン",
    "友達紹介",
    "紹介コード",
    "キャンペーン",
    "ポイ活",
    "ポイントサイト",
    *CANONICAL_SITES,
    *_RAW_SITE_ALIASES.keys(),
}

INVALID_PROJECT_KEYS: set[str] = {
    _make_lookup_key(name) for name in _RAW_INVALID_PROJECTS if _make_lookup_key(name)
}

_SITE_KEYWORD_PATTERNS: list[str] = sorted(
    {
        *(unicodedata.normalize("NFKC", k).lower() for k in _RAW_SITE_ALIASES.keys()),
        "ポイントサイト",
    },
    key=len,
    reverse=True,
)


def load_custom_aliases(path: str = DEFAULT_ALIASES_PATH) -> tuple[dict[str, str], dict[str, str]]:
    """
    任意の aliases.json から追加のサイト名・案件名エイリアスを読み込み、
    組み込み辞書とマージして返す。
    """
    site_map = dict(SITE_ALIASES)
    project_map = dict(PROJECT_ALIASES)

    if not path or not os.path.exists(path):
        return site_map, project_map

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"⚠️ aliases.json の読み込みに失敗しました ({path}): {e}")
        return site_map, project_map

    if isinstance(data, dict):
        raw_site = data.get("site_aliases")
        if isinstance(raw_site, dict):
            for k, v in raw_site.items():
                if isinstance(k, str) and isinstance(v, str) and v.strip():
                    key = _make_lookup_key(k)
                    if key:
                        site_map[key] = sanitize_text(v)

        raw_project = data.get("project_aliases")
        if isinstance(raw_project, dict):
            for k, v in raw_project.items():
                if isinstance(k, str) and isinstance(v, str) and v.strip():
                    key = _make_lookup_key(k)
                    if key:
                        project_map[key] = sanitize_text(v)

    return site_map, project_map


def sanitize_text(value: str) -> str:
    """NFKC正規化・HTMLタグ除去・制御文字除去・連続空白の圧縮を行う。"""
    text = unicodedata.normalize("NFKC", str(value))
    text = _HTML_TAG_RE.sub("", text)
    text = text.replace("<", "").replace(">", "")
    text = _CONTROL_CHAR_RE.sub(" ", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text


def normalize_site_name(
    site_name: str | None,
    aliases_path: str = DEFAULT_ALIASES_PATH,
) -> str | None:
    """サイト名を既定リストの正規名に変換する。該当しない場合は None を返す。"""
    if not isinstance(site_name, str):
        return None

    cleaned = sanitize_text(site_name)
    if not cleaned:
        return None

    lookup_key = _make_lookup_key(cleaned)
    if not lookup_key:
        return None

    site_map = load_custom_aliases(aliases_path)[0] if os.path.exists(aliases_path) else SITE_ALIASES
    canonical = site_map.get(lookup_key)
    if canonical in CANONICAL_SITES:
        return canonical

    return None


def _strip_outer_brackets(text: str) -> str:
    """文字列全体が【】「」『』で囲まれている場合のみ外側の括弧を外す。"""
    result = text.strip()
    changed = True
    while changed and len(result) >= 2:
        changed = False
        for opening, closing in _OUTER_BRACKETS:
            if result.startswith(opening) and result.endswith(closing):
                inner = result[1:-1].strip()
                if inner and opening not in inner and closing not in inner:
                    result = inner
                    changed = True
    return result


def normalize_project_name(
    project_name: str | None,
    aliases_path: str = DEFAULT_ALIASES_PATH,
) -> str | None:
    """案件名をサニタイズ・名寄せし、無効な名称の場合は None を返す。"""
    if not isinstance(project_name, str):
        return None

    cleaned = sanitize_text(project_name)
    cleaned = _strip_outer_brackets(cleaned)
    if not cleaned or len(cleaned) > 80:
        return None

    lookup_key = _make_lookup_key(cleaned)
    if not lookup_key or lookup_key in INVALID_PROJECT_KEYS:
        return None

    project_map = (
        load_custom_aliases(aliases_path)[1] if os.path.exists(aliases_path) else PROJECT_ALIASES
    )
    return project_map.get(lookup_key, cleaned)


def normalize_points(
    points: Any,
    min_points: int = 1,
    max_points: int = 1_000_000,
) -> int | None:
    """ポイント値を整数にパースし、許容範囲内かを検証する。"""
    if isinstance(points, bool) or points is None:
        return None

    parsed: int | None = None
    if isinstance(points, int):
        parsed = points
    elif isinstance(points, float):
        if points.is_integer():
            parsed = int(points)
        else:
            return None
    elif isinstance(points, str):
        text = sanitize_text(points).replace(",", "")
        if not text:
            return None
        match = re.fullmatch(
            r"([0-9]+)\s*(?:pt|pts|p|ポイント|円|円相当)?",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            parsed = int(match.group(1))
        else:
            return None
    else:
        return None

    if parsed < min_points or parsed > max_points:
        return None

    return parsed


def normalize_record(
    site_name: str | None,
    project_name: str | None,
    points: Any,
    min_points: int = 1,
    max_points: int = 1_000_000,
    aliases_path: str = DEFAULT_ALIASES_PATH,
) -> dict[str, Any] | None:
    """(site_name, project_name, points) をまとめて正規化・検証する。"""
    norm_site = normalize_site_name(site_name, aliases_path=aliases_path)
    norm_project = normalize_project_name(project_name, aliases_path=aliases_path)
    norm_points = normalize_points(points, min_points=min_points, max_points=max_points)

    if norm_site is None or norm_project is None or norm_points is None:
        return None

    return {
        "site_name": norm_site,
        "project_name": norm_project,
        "points": norm_points,
    }


def contains_site_keyword(text: str, aliases_path: str = DEFAULT_ALIASES_PATH) -> bool:
    """RSS事前フィルタ用: テキスト内にポイントサイト名・別名・'ポイントサイト' を含むか判定する。"""
    if not text:
        return False

    lowered = unicodedata.normalize("NFKC", text).lower()
    if os.path.exists(aliases_path):
        site_map, _ = load_custom_aliases(aliases_path)
        compact = _make_lookup_key(lowered)
        for key in site_map.keys():
            if len(key) >= 2 and key in compact:
                return True

    for pattern in _SITE_KEYWORD_PATTERNS:
        if pattern in lowered:
            return True

    return False
