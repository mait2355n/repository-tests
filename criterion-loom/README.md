# Criterion Loom の試験

[Criterion Loom](https://github.com/mait2355n/criterion-loom) の開発用の試験と期待値をここで管理する。利用者が導入したファイルを確認するだけなら、インストール済みの `semantic-guard verify` で足りる。

## 以前のオプションからの移行

`semantic-guard verify --fixtures` と `--metamorphic` の役割は [calibration.py](calibration.py) に移した。判定用のデータは [workflow_tests/fixtures](workflow_tests/fixtures/) にだけ置く。通常のインストールや配布物の作成でこのリポジトリを取得する必要はない。

インストール済みのパッケージを調べるには、その環境の Python を使って次を実行する。コマンドはすべてこの試験リポジトリのルートを起点にしている。

```sh
python -I criterion-loom/calibration.py
```

結果は JSON で、`ok` は付属例、書き換えと条件の欠落を確かめた総合結果を示す。`fixtures` に入力例と期待値の照合、`metamorphic.invariance` に表記を変えたときの安定性、`metamorphic.sensitivity` に必要な条件を外したときの検出結果が入る。対応する例や件数が欠けた場合は成功扱いにしない。

## 本体と組み合わせる

Git、uv、Python 3.13、Lean 4.36.0 と付属の Lake を用意する。以下では本体と共通語彙のコピーをこのリポジトリの隣に置く。

```sh
uv run --no-project --python 3.13 criterion-loom/run.py ../criterion-loom
uv run --no-project --python 3.13 criterion-loom/check_distribution.py ../criterion-loom
```

最初のコマンドは本体と試験のコミットを一時領域に展開し、日本語の追加依存を含む環境を構築する。作業中の未コミットのファイルは使わない。二つ目は本体の作業ツリーから wheel とソース配布物を作り、試験ファイルの混入と共通語彙の一致を調べる。別の環境に wheel を導入し、CLI、MCP の8ツール、旧オプションの案内、共通処理と方向の判定、外部データによる照合を確かめる。キャッシュがある場合は両コマンドに `--offline` を追加できる。

| 対象 | 内容 |
|---|---|
| [tests](tests/) | 基本機能と共通実装の134件 |
| [tests_v2](tests_v2/) | 原文の照合、CLI、MCP、査読例、導入と配布の検査など178件 |
| [workflow_tests](workflow_tests/) | 作業手順の612件、照合用の入力と期待値 |
| [fixtures](fixtures/) | 要求の関係を検査する資料 |

全件実行では924件を省略せず、付属103例、書き換え1,595件、条件の欠落に関する31規則を確認する。`--contracts 3.11` などは Python の互換性を確かめる部分実行。Lean がないときは、その旨を報告した実カーネル用の34件をこの部分実行に限って除く。

## 同じ配布物を別の環境で調べる

[CI](../.github/workflows/criterion-loom.yml) は Linux で作った wheel とソース配布物を macOS と Windows にも渡す。各環境で本体のコミット、Git のツリー、ファイル名と内容を照合してから wheel を導入する。macOS と Windows では各環境で作った配布物も別に試す。

手元で再現するには、変更のない本体と、まだ存在しない保存先を指定する。以下はシェルでの例。

```sh
commit=$(git -C ../criterion-loom rev-parse HEAD)
uv run --no-project --python 3.12 criterion-loom/check_distribution.py ../criterion-loom --save-dist ../bound --expected-commit "$commit"
```

出力の `Distribution` 行にあるコミットと `manifest SHA-256` の値を、配布物とは別に控える。`bound` の4ファイルを移し、受取側で同じ本体を用意する。下の `commit` と `digest` には作成時に控えた値を入れる。

```sh
uv run --no-project --python 3.12 criterion-loom/check_distribution.py ../criterion-loom --from-dist ../bound --expected-commit "$commit" --manifest-sha256 "$digest"
```

受取側では配布物や照合記録を作り直さない。記録まで差し替わったときも、作成時の値と一致しなければ導入前に停止する。照合はファイルの一致を検査する。作成者の身元やビルドの出所は保証しないため、信頼できる配布物にだけ使う。

## 版の対応と更新

[suite.json](suite.json) の `source_objects` に本体の各対象パスの Git オブジェクト ID、`test_trees` に試験側の ID を記録した。履歴をまとめても、対象の内容が同じなら同じ組合せとして照合できる。`--ref` で本体のコミットを選べる。対象のソースが記録と異なる場合、既定では実行前に停止する。`--candidate` は新しい本体を試すための明示指定で、試験側の整合性と件数の検査は維持する。

実行時の出力には本体と試験のコミット ID がそれぞれ `Source` と `Tests` に残る。手元の試験の版を本体の CI がいつ採用したか調べるには、両方の履歴がある状態で試験リポジトリのルートから次を実行する。先頭がこの版を取り入れたコミットで、後から別の版に替えた場合はその変更も表示される。

```sh
git -C ../criterion-loom log --reverse --format="%H %s" -S"$(git rev-parse HEAD)" -- .github/workflows/ci.yml
```

本体の [CI](https://github.com/mait2355n/criterion-loom/blob/main/.github/workflows/ci.yml) は、このリポジトリの [ワークフロー](../.github/workflows/criterion-loom.yml) と試験を同じコミットに固定して呼ぶ。CI は変更候補も調べる。新しい組合せを記録する際は、期待値の変更理由を確認し、対応するファイルと `suite.json` を一緒に更新する。

`--check-since BASE --check-only` は、試験分離を終えた基点より後の各本体コミットを調べる。途中で試験を追加してから消した場合も対象になる。試験の削除や CI 設定の変更も検出するので、移行コミットを含む範囲には使わない。パスとファイル名で判定できない内容は別に確認する。

## 共通語彙との連携

```sh
uv run --no-project --python 3.13 criterion-loom/check_work_vocabulary.py ../criterion-loom ../work-vocabulary
```

[Work Vocabulary](https://github.com/mait2355n/work-vocabulary) の採用版と本体の8モジュールを照合する。一時複製で上流だけが進んだ場合、手元に編集が残る場合、書き込み途中の失敗、明示更新と復帰、モジュールの欠落や Lean の版の不一致を確かめる。元の作業コピーは変更しない。

[旧版の検査プログラムと記録](history/v1/)は作成時の範囲を保って保存した。[利用条件](LICENSE)は Criterion Loom の原本から引き継いだ。
