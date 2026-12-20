# Criterion Loom の試験

対象は [mait2355n/criterion-loom](https://github.com/mait2355n/criterion-loom)。[suite.json](suite.json) に本体と試験が対応する版を記録した。
本体の候補は `d747613`、元の試験を取り出した版は `8755227`。これらの識別子は手元のGitオブジェクトを指す。GitHubの本体側で両方の版が取得できるとは限らない。

| ディレクトリ | 内容 |
|---|---|
| `tests` | 判定器、入力検証、公開名などの134試験 |
| `tests_v2` | 方向判定、原文位置、決定履歴、CLI・MCPなどの140試験 |
| `workflow_tests` | 作業手順の612試験、入力例と期待値、過去の実例 |
| `fixtures` | 要求の関係を確認する試験用データ |

## 実行

Git、Python 3.13、uv、Lean 4.36.0の利用環境を使う。以下はこの試験用リポジトリの直下から実行する例。本体のチェックアウトを隣の `criterion-loom` としている。

```sh
uv run --no-project --python 3.13 criterion-loom/run.py ../criterion-loom --ref d747613
```

必要な依存がキャッシュにある場合は `--offline` を付けられる。試験用リポジトリのHEADと、本体の指定したコミットだけを読む。未コミットの変更は取り込まない。本体と試験を一時ディレクトリで組み合わせ、そこに依存を導入する。本体の作業ファイルは書き換えない。

成功条件は3群の計886試験が省略なしで通過し、付属103例と書き換え1,595件が一致すること。各試験群の件数を独立に照合する。実行結果は検査した版と入力の範囲に限る。

## 本体コミットの確認

```sh
uv run --no-project --python 3.13 criterion-loom/run.py ../criterion-loom --ref d747613 --check-since c609b09 --check-only
```

`--check-since` は基点の後に加わる全コミットを調べる。途中で試験を加えて後から消しても検出する。既存の試験・入力例のパス、検証用ディレクトリ、CI定義や代表的な試験ファイル名を調べる。通常のソース中に埋め込まれた試験の意図までは判別しない。履歴や送信先の設定は変更しない。

## 版の更新

本体の依存ファイルのGitオブジェクトが一致する限り、対応する別のコミットも検査できる。新しい版を取り込むときは対象の試験と入力例を更新し、`suite.json` の対応版、各ディレクトリのGitツリーID、期待件数を合わせて更新する。試験本文に適用されるライセンスは [LICENSE](LICENSE) に記載した。

## 共通語彙との連携

[Work Vocabulary](https://github.com/mait2355n/work-vocabulary) のうち8モジュールを同梱する本体用の[連携試験](check_work_vocabulary.py)。本体の候補 `70ef5cf` には `work-vocabulary.lock.json` と `scripts/work_vocabulary.py` がある。この版はローカルの候補で、公開中の本体だけでは取得できない場合がある。語彙側の[単独試験](../work-vocabulary/)には本体は不要。

```sh
uv run --no-project --python 3.13 criterion-loom/check_work_vocabulary.py ../criterion-loom ../work-vocabulary --ref 70ef5cf
```

一時複製の中で、本体に記録した版、語彙側のコミット、同梱ファイルの中身を照合する。上流だけが進んだ場合、未コミットの編集、書き込み途中の失敗、明示更新と元の版への復帰、必要なモジュールの欠落、範囲外の依存、Lean 版の不一致を調べる。元のリポジトリの履歴は変更しない。
