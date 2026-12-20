# Work Vocabulary の試験

[Work Vocabulary v0.2.0](https://github.com/mait2355n/work-vocabulary/tree/v0.2.0) の定義、用例と索引を調べる。語彙のコミットと試験用ファイルの Git ツリーは [suite.json](suite.json) に記録した。

## 実行

Git、Lean 4.36.0 と付属の Lake、Python 3.13 を使う。次の例は `repository-tests` の直下から実行する。隣に語彙のリポジトリがある場合は最初の行を省ける。

```sh
git clone --branch v0.2.0 https://github.com/mait2355n/work-vocabulary.git ../work-vocabulary
uv run --no-project --python 3.13 work-vocabulary/run.py ../work-vocabulary --ref v0.2.0
```

`uv` の代わりにインストール済みの Python 3.13 で直接実行できる。検索・絞り込み・キーボード操作まで確認するときは末尾に `--index` を付ける。この場合は Node.js と Chrome または Chromium も使う。表示確認は別の一時プロファイルで行う。

実行時は両リポジトリのコミットから一時ディレクトリにファイルを取り出す。そこにだけ試験用の Lean ライブラリを加えてビルドする。`--ref` は記録したコミットと照合し、省略時には記録した版を使う。元の作業ファイルには書き込まない。

| 対象 | 確かめること |
|---|---|
| [具体例](suite/Tests/Scenarios.lean)・[外部の問題](suite/Tests/External.lean) | 173件の例と、別に作った38件の問題を事前に定めた答えと照合する。 |
| [証明例](suite/Tests/Laws.lean)・[最小の使用例](suite/Tests/StarterExamples.lean) | 12件の証明例と、語の適用範囲や採否を扱う6件を確かめる。 |
| [共通の採否規則](suite/Tests/ReviewRules.lean) | 17件で参照の食い違い、撤回済みの参照、保留、対立、未読の末尾などを区別する。 |
| [型と定理](suite/verify.py) | 正しい入力を通し、単位や判断者などを取り違えた8種類を拒否する。104定理について依存する公理を調べる。 |
| [規則の変更](suite/tools/faults.py) | 元の条件が通り、意図的に規則を変えた13件では該当する条件で失敗することを調べる。 |
| [辞書と索引](suite/expectations.json) | 9分類110語と40例、宣言名と関連語、Lean が出力した JSON と再生成した文書を照合する。 |

問題と照合処理は制作の共通語彙 0.1.0 の配布物から移し、0.2.0 の採否規則を個別に確かめる問題を追加した。辞書の項目と例は、0.1.0 の出力を使って比較する。語彙は版番号を除いた JSON、制作例は出力ファイル全体を照合する。日本語での定義が妥当か、定義案を採用するかはこの試験では決まらない。

## 次の版を取り込む

意図した変更を確認してから `suite/expectations.json` の版と該当する期待値を改める。試験をステージした後、リポジトリ直下で `git rev-parse "$(git write-tree):work-vocabulary/suite"` を実行し、得た値を `suite.json` の `suite_tree` に記す。同時に語彙側のコミットを `source_revision` に記録する。コミット後に同じ実行手順で照合する。

[Criterion Loom との連携](../criterion-loom/README.md#共通語彙との連携)は、対応する本体を用意できる場合に別に確かめられる。
