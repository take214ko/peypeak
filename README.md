# PeyPeak 🏔️

複数のポイントサイト（モッピー、ハピタスなど）にまたがる案件ポイントの **過去最高値** を **RSS フィード＋Gemini API による自動収集（GitHub Actions 定期実行）** と **Discord 投稿** の両方から記録し、GitHub Pages で静的に比較・閲覧できる Web アプリケーションです。

- **開発体制**: 個人開発（企画・設計・実装・自動化・GitHub Pages 公開まで全工程を1人で担当）
- **運用コスト**: 維持費 **0 円**（GitHub Actions・GitHub Pages・Gemini API 無料枠で構成）

### 技術スタック

| 領域 | 使用技術 |
| --- | --- |
| フロントエンド | HTML5 / CSS3（レスポンシブ・ダークモード対応）/ Vanilla JavaScript |
| 自動収集 | Python 3.12 / `requests` / 標準ライブラリ `xml.etree.ElementTree`（RSS 2.0・Atom 1.0・RSS 1.0/RDF） |
| AI 構造化抽出 | Google Gemini API（`google-genai` / Pydantic `response_schema`） |
| データ管理 | JSON 正本（`data.json`）/ SQLite（Discord Bot 併用時） |
| CI・配信 | GitHub Actions（1日2回 cron・手動実行）/ GitHub Pages / GitHub Contents API |
| Discord 連携 | `discord.py` / `aiohttp` / `python-dotenv` |
| テスト | Python 標準ライブラリ `unittest`（モックによるオフライン E2E・単体テスト） |

---

## 1. 主な機能

### Web ボード（`index.html`）
- **サマリー KPI カード（4枚）**: 登録レコード数（＋ユニーク案件数）、対象サイト数、最高ポイント記録、最終更新日時を自動集計して表示。
- **リアルタイム検索**: 案件名・サイト名の部分一致検索（ワンクリックのクリアボタン付き）。
- **サイト別絞り込みチップ**: 登録件数付きチップで対象サイトを素早くフィルタリング。
- **5種類の並び替え**: 更新が新しい順／ポイントが高い順／ポイントが低い順／案件名順／サイト名順（ドロップダウン・テーブルヘッダークリック両対応）。
- **2つの表示モード切替**:
  - **📋 一覧表示**: 11サイト対応のカラーバッジ付きテーブル。複数サイトに登録がある案件の最高値には **`👑 最高`** バッジを自動付与。
  - **⚖️ 案件別比較**: 同一案件をカード化し、サイト別の棒グラフと **`最大差 +〇〇 pt`** バッジで横断比較。
- **レスポンシブ・ダークモード・XSS 対策**: 幅 640px 以下ではテーブルをカード表示へ自動変換し、OS の `prefers-color-scheme: dark` に自動追従。全データ描画に `textContent` を使用し、外部 RSS 由来データによる XSS を防止。
- **モッピー紹介コード＆ワンクリックコピー**: 紹介コード欄にコピーボタン（Clipboard API＋フォールバック）を搭載。プレースホルダー状態では誤コピー防止のため無効化され、実コード記入で自動有効化。

### RSS 自動収集（`pointget/collector.py` / GitHub Actions）
ポイントサイト本体への直接スクレイピングは利用規約リスクやサイト改修の影響が大きいため避け、**公開 RSS 記事を巡回して Gemini API で案件情報を抽出する方式**を採用しています。

1. **フィード巡回**（`pointget/rss_fetcher.py` / `pointget/feeds.json`）: Google ニュース検索 RSS（3件）・note.com ハッシュタグ RSS（3件）・ポイ活ブログ RSS（3件）を毎日 **JST 09:00 / 21:00** に自動取得（14日以内・各フィード最大15件）。
2. **事前フィルタ & 重複防止**: 既処理記事 ID（`pointget/processed_entries.json`）をスキップし、タイトル・本文に「ポイントサイト名」と「ポイント・金額の数値（例: `15,000pt`、`1万円`）」の両方を含む記事のみ抽出対象に残すことで API 消費を最小化。
3. **Gemini API 構造化抽出**（`pointget/gemini_extractor.py`）: 5件ずつのバッチで Gemini に渡し、`site_name` / `project_name` / `points` を JSON で取得。ポイントインカム・ECナビ・Powl・アメフリ（10pt=1円）、ちょびリッチ（2pt=1円）を **1pt = 1円相当** に統一し、友達紹介特典や `%還元` のみの記事は除外。`503`/`429` 等の一時エラーは指数バックオフで自動リトライし、失敗バッチは未処理のまま次回再試行。
4. **自動コミット & 配信**（`.github/workflows/collect-data.yml`）: 新規案件や過去最高値更新、または既処理状態の更新がある場合のみ `data.json` と `pointget/processed_entries.json` を自動コミット＆プッシュし、GitHub Pages へ反映。

### 表記ゆれ正規化 & 過去最高値管理（`pointget/normalizer.py` / `pointget/data_store.py`）
- 既定 **11サイト**（モッピー、ハピタス、ちょびリッチ、ポイントインカム、ポイントタウン、A8ネット、ECナビ、ワラウ、Powl、ニフティポイントクラブ、アメフリ）に対応。
- サイト名・案件名の表記ゆれを統一し、同一案件の分散を防止。
  - 例: `MOPPY` → `モッピー`、`OLEIVE` / `olive` → `Olive`、`JCBcardw` → `JCB CARD W`、`UNEXT` → `U-NEXT`、`UFJ銀行` → `三菱UFJ銀行`
- 任意の `pointget/aliases.json` を配置すると独自ルールを追加可能。
- 既存記録を上回った場合のみ `highest_points` と `updated_at` を更新し、同値・下回る値では過去記録と更新日時を保持。
- 一時ファイル＋`os.replace()` によるアトミック書き込みで `data.json` の破損を防止。

### Discord Bot 連携（併用可能）
- `pointget/bot.py`・`db_manager.py`・`github_manager.py` により、Discord に投稿した案件テキストも Gemini API 解析 → 表記ゆれ正規化 → SQLite へ過去最高値 Upsert → GitHub Contents API 経由でルート `data.json` へ自動反映できます。RSS 自動収集パイプラインと併用可能です。

---

## 2. 背景・課題と維持費 0 円構成

複数のポイントサイトで案件ごとの過去最高値を比較・記録するには、毎回手作業で確認・メモする手間がかかります。  
この手間を解消しつつ、常時稼働サーバーやクラウド DB のホスティング費用をかけずに **維持費 0 円で運用できる仕組み** を構築しました。

### RSS 自動収集パイプライン（メイン・PC 起動不要）

```text
ポイ活ブログ / Google ニュース / note ハッシュタグ RSS
  ↓
GitHub Actions（毎日 JST 09:00 / 21:00・手動実行）
  ↓
pointget/rss_fetcher.py（RSS / Atom / RDF 取得・HTML 除去・事前フィルタ）
  ↓
pointget/gemini_extractor.py（Gemini API 構造化抽出・1pt=1円換算）
  ↓
pointget/normalizer.py & data_store.py（表記ゆれ正規化・過去最高値マージ）
  ↓
data.json & pointget/processed_entries.json 自動コミット・プッシュ
  ↓
GitHub Pages（静的配信）
```

### Discord 投稿パイプライン（併用可能）

```text
Discord 投稿
  ↓
Gemini API（構造化解析）& 表記ゆれ正規化
  ↓
SQLite（過去最高値 Upsert）
  ↓
data.json 出力
  ↓
GitHub Contents API（非同期自動プッシュ）
  ↓
GitHub Pages（静的配信）
```

### 維持費 0 円構成を選んだ理由
本ツールは定期実行時や Discord 投稿時にのみデータが更新される特性があるため、常時稼働のバックエンド API サーバーは不要です。  
GitHub Actions でデータ更新をバッチ実行し、出力した静的ファイル（`data.json`）を GitHub Pages で配信する構成にすることで、収集・公開・運用の維持費を 0 円に抑えています。

---

## 3. セットアップ・運用ガイド

### ① GitHub Actions 自動収集の有効化
1. GitHub リポジトリの **`Settings` → `Secrets and variables` → `Actions`** を開きます。
2. **`Secrets`** タブで **`New repository secret`** を選択し、以下を登録します。
   - Name: `GEMINI_API_KEY`
   - Secret: Google AI Studio で発行した API キー
3. （任意）使用する Gemini モデルを変更したい場合は、**`Variables`** タブで `GEMINI_MODEL` を登録します（未設定・空文字の場合は `gemini-flash-latest` を使用）。
4. **`Actions`** タブで **`Collect PeyPeak Data`** を選択し、**`Run workflow`** から手動実行して動作を確認します（`dry_run` をオンにすると `data.json` を書き換えずにテストできます）。
5. 以降は毎日 **JST 09:00 / 21:00**（UTC `00:00 / 12:00`）に自動実行されます。

### ② GitHub Pages 公開と紹介コードの設定
1. GitHub リポジトリの **`Settings` → `Pages`** で公開ブランチ（例: `main` / `/ (root)`）を設定します。
2. 紹介コードを使う場合は、`index.html` の `id="referral-code"` 要素内にある `[あなたの紹介コードを入れる]` を自身の紹介コードに書き換えると、コピーボタンが自動で有効化されます。

### ③ 収集元フィード・表記ゆれルールのカスタマイズ
- **RSS フィードの追加・停止**: `pointget/feeds.json` の `feeds` 配列を編集します（`enabled: false` で一時停止可能）。毎週まとめ記事を書いているポイ活ブログや note クリエイターの RSS URL を追加すると収集精度を高められます。
- **独自の表記ゆれ追加**: 必要に応じて `pointget/aliases.json` を作成すると、組み込み辞書にマージされます。

```json
{
  "site_aliases": {
    "もっぴ": "モッピー"
  },
  "project_aliases": {
    "楽天カ-ド": "楽天カード"
  }
}
```

### ④ ローカル実行・プレビュー・テストコマンド

```powershell
# ローカルで Web ボードをプレビュー（http://localhost:8765/）
python -m http.server 8765

# 既存 data.json の表記ゆれ正規化のみ実行
python pointget/collector.py --normalize-only

# ファイルを書き換えずに自動収集をテスト実行
python pointget/collector.py --dry-run

# ユニットテストの実行（21件）
python -m unittest discover -s tests -v
```

---

## 4. ファイル構成

```text
.
├── .github/
│   └── workflows/
│       └── collect-data.yml     # GitHub Actions 定期収集ワークフロー
├── index.html                   # GitHub Pages 公開用フロントエンド（検索・絞り込み・比較・スマホ対応・XSS対策済）
├── data.json                    # GitHub Pages 配信用の案件データ正本（自動更新）
├── requirements.txt             # Python 依存パッケージ
├── README.md                    # プロジェクトドキュメント
├── tests/
│   └── test_collector.py        # ユニットテスト（正規化・マージ・RSS・Gemini・コレクター・DB）
└── pointget/
    ├── __init__.py
    ├── collector.py             # RSS 自動収集コレクター CLI エントリポイント
    ├── feeds.json               # 収集対象 RSS フィードと抽出設定
    ├── processed_entries.json   # 既処理 RSS 記事 ID 一覧（重複解析防止）
    ├── rss_fetcher.py           # RSS 2.0 / Atom 1.0 / RSS 1.0(RDF) 取得・事前フィルタ
    ├── gemini_extractor.py      # Gemini API 構造化抽出・1pt=1円換算・指数バックオフリトライ
    ├── normalizer.py            # サイト名 / 案件名 / ポイントの表記ゆれ正規化・異常値除外
    ├── data_store.py            # data.json 正規化・過去最高値マージ・アトミック保存
    ├── bot.py                   # Discord Bot 本体（メッセージ受信・Gemini 解析・各処理の連携）
    ├── db_manager.py            # SQLite 初期化・過去最高値 Upsert・data.json エクスポート
    └── github_manager.py        # GitHub Contents API による data.json の非同期自動プッシュ
```

---

## 5. 工夫した点・技術的ポイント

- **フロントエンド UI/UX と安全性（`index.html`）**: ビルドツール不要の単一 HTML 構成のまま、検索・絞り込み・並び替え・案件別棒グラフ比較・レスポンシブ・ダークモード・ワンクリックコピーを実装。外部データ描画はすべて `textContent` に徹底し XSS を防止。
- **低コスト＆規約配慮の RSS 収集（`pointget/rss_fetcher.py` / `pointget/gemini_extractor.py`）**: ポイントサイト本体を直接スクレイピングせず、公開 RSS フィードを事前フィルタ＋5件バッチで Gemini 解析。既処理 ID 管理・サイト別レート換算（1pt=1円相当）・`503`/`429` リトライを実装。
- **データ品質と破損防止（`pointget/normalizer.py` / `pointget/data_store.py`）**: 表記ゆれを自動統合し、過去最高値更新時のみ `updated_at` を変更。一時ファイル＋`os.replace()` で書き込み途中の破損を回避。
- **SQLite 異常値ガード（`pointget/db_manager.py`）**: `(site_name, project_name)` の `UNIQUE` 制約と `ON CONFLICT ... DO UPDATE` により、最高値更新時のみ `updated_at` を更新。範囲チェック（`0 <= points <= 1,000,000`）で異常値混入を防止。
- **非同期 GitHub 同期（`pointget/github_manager.py`）**: `aiohttp` で既存ファイルの `sha` を取得し、Base64 エンコードした `data.json` を `PUT` で更新（未作成時の 404 にも対応）することで、Discord Bot のイベントループを止めずに公開データを同期。

---

## 6. 既知の課題と学び

### 起動時のバックログ処理がスキップされる課題（Discord Bot）
- `pointget/bot.py` の `on_ready()` において、起動直後に `mark_all_current_messages_as_processed()` で既存メッセージをすべて処理済み（`processed_messages.json`）として記録した直後に `process_backlog_messages()` を呼び出しています。
- その結果、Bot がオフラインの間に投稿された未処理メッセージも先に既読扱いとなり、バックログ処理が実質的にスキップされてしまいます。今後は初回導入時の既読化と通常起動時の未処理回収を分離する設計へ見直す必要があります。

### 生成 AI への過度な依存によるブラックボックス化の反省
- 初期開発で生成 AI にコード生成を任せすぎた結果、上記 `on_ready()` の実行順序のような細かな挙動や全体フローを十分に把握しきれないままブラックボックス化してしまった点があります。
- この経験を通じ、設計・仕様判断・処理フローの検証は自身で行い、生成 AI は局所的な実装補助や調査に留めるという役割分担の重要性を学びました。
