# PeyPeak

複数ポイントサイトの案件ポイントの過去最高値を Discord 投稿から自動記録し、GitHub Pages で静的に閲覧できるツールです。

- **開発体制**: 個人開発（企画・設計・実装・GitHub Pages 公開まで全工程を1人で担当）

## 1. 背景・課題

複数のポイントサイト（モッピー、ハピタスなど）にまたがる案件のポイント数を比較し、過去の最高値を把握・管理するには毎回手作業で確認する手間がかかります。  
この比較・記録の手間を省きつつ、サーバー代やDB利用料をかけずに **維持費0円で運用できる仕組み** を構築することを目的に開発しました。

## 2. システム構成と維持費0円構成を選んだ理由

```text
Discord 投稿
  ↓
Gemini API（構造化解析）
  ↓
SQLite（過去最高値 Upsert）
  ↓
data.json 出力
  ↓
GitHub Contents API（自動プッシュ）
  ↓
GitHub Pages（静的配信）
```

### 処理の流れ
1. Discord に案件テキストを投稿すると、`pointget/bot.py` がメッセージを受信します。
2. Gemini API（`gemini-2.0-flash`）でテキストを解析し、`site_name`・`project_name`・`points` を JSON 形式で抽出します。
3. `pointget/db_manager.py` がローカルの SQLite（`peypeak.db`）に対して Upsert を行い、新規案件または過去最高値の更新時のみ `data.json` を書き出します。
4. `pointget/github_manager.py` が GitHub Contents API 経由でリポジトリ上の `data.json` を自動更新し、GitHub Pages 上の `index.html` から `fetch('data.json')` で最新データを表示します。

### 維持費0円構成を選んだ理由
常時稼働のバックエンド API サーバーやクラウド DB を用意すると、ホスティング費用や管理コストが発生します。  
本ツールは Discord 投稿時にのみデータが更新される特性があるため、DB の更新結果を静的ファイル（`data.json`）として出力し、GitHub Contents API 経由で GitHub Pages に反映させる静的配信構成とすることで、Web 公開・データ配信にかかる維持費を0円に抑えています。

## 3. ファイル構成

```text
.
├── index.html                   # GitHub Pages 公開用フロントエンド（data.json を fetch して一覧表示）
├── data.json                    # GitHub Pages 配信用の案件データ（Bot により自動更新）
└── pointget/
    ├── bot.py                   # Discord Bot 本体（メッセージ受信・Gemini 解析・各処理の連携）
    ├── db_manager.py            # SQLite 初期化・過去最高値 Upsert・data.json エクスポート
    └── github_manager.py        # GitHub Contents API による data.json の非同期自動プッシュ
```

## 4. 工夫した点・見てほしいポイント

### `pointget/db_manager.py`：過去最高値の Upsert と異常値ガード
- `(site_name, project_name)` に `UNIQUE` 制約を設定し、`INSERT ... ON CONFLICT(site_name, project_name) DO UPDATE SET highest_points = MAX(projects.highest_points, excluded.highest_points)` を用いることで、既存記録を上回った場合のみ最高値を更新する仕組みを SQL レベルで実現しています。
- DB 書き込み前に整数変換と範囲チェック（`0 <= points <= 1,000,000`）を行い、抽出ミス等による異常値の混入を防ぐガードを設けています。

### `pointget/github_manager.py`：SHA 取得＋非同期 PUT による自動同期
- `aiohttp` を用いて GitHub Contents API に非同期アクセスし、事前に `GET` で既存ファイルの `sha` を取得したうえで、Base64 エンコードした `data.json` を `PUT` で更新しています（ファイル未作成時の 404 にも対応）。
- Discord Bot の非同期処理（イベントループ）を止めずに、リポジトリ上の公開データを自動更新できます。

### `pointget/bot.py`：JSON 構造化出力・名寄せ・503 指数バックオフリトライ
- Gemini API 呼び出し時に `response_mime_type="application/json"`・`temperature=0.1` を指定し、機械的にパースしやすい構造化 JSON を安定して取得しています（単一案件・複数案件の配列の両方に対応）。
- プロンプト内でサイト名の既定リスト（モッピー、ハピタス、ちょびリッチ、ポイントインカム、ポイントタウン、A8ネット）へのカタカナ名寄せを指示し、表記ゆれによるデータ分散を抑えています。
- API の一時的な `503` エラーに対して最大3回・指数バックオフ（`2 ** attempt` 秒待機）で自動リトライする処理を実装しています。

## 5. 既知の課題と学び

### 起動時のバックログ処理がスキップされる課題
- `pointget/bot.py` の `on_ready()` において、起動直後に `mark_all_current_messages_as_processed()` で既存メッセージをすべて処理済み（`processed_messages.json`）として記録した直後に `process_backlog_messages()` を呼び出しています。
- その結果、Bot がオフラインの間に投稿された未処理メッセージも先に既読扱いとなり、バックログ処理が実質的にスキップされてしまいます。今後は初回導入時の既読化と通常起動時の未処理回収を分離する設計へ見直す必要があります。

### 生成AIへの過度な依存によるブラックボックス化の反省
- 開発を進める中で生成AIにコード生成を任せすぎた結果、上記 `on_ready()` の実行順序のような細かな挙動や全体フローを十分に把握しきれないままブラックボックス化してしまった点があります。
- この経験を通じ、設計・仕様判断・処理フローの検証は自身で行い、生成AIは局所的な実装補助や調査に留めるという役割分担の重要性を学びました。
