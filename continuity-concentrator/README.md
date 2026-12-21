# Continuity Concentrator の回帰試験

[本体](https://github.com/mait2355n/continuity-concentrator)で原文を保存し、別の担当が訂正後の記録を調べる一連の操作を確かめる。日常の利用に試験の入手は不要。試験は合成資料と一時台帳を使う。

## 対応する版

本体 0.2.0 以降では本体の `.github/workflows/ci.yml` が試験のコミットを固定する。本体の各コミットに対応する試験を得るには[本体の開発手順](https://github.com/mait2355n/continuity-concentrator/blob/main/CONTRIBUTING.md)に従う。このディレクトリを移す前の本体では当時の同梱試験を使う。`suite.json` の `previous_source` は移設前の基準版。

## 手元で実行する

macOS または Linux で Git、Python 3.11 以上と uv を用意する。二つのリポジトリを隣に置き、repository-tests のルートから実行する。

```sh
python3 continuity-concentrator/run.py ../continuity-concentrator --python 3.13 --distribution
```

- 既定では双方の HEAD のコミットを使う。未コミットの本体変更は対象に入らない。`--ref` で本体の版を指定できる。
- 一時領域に指定コミットを取り出し、同梱禁止のファイルと文書のリンク、説明とソースの対応を確認する。試験を重ねる前に本体を検査する。
- 全試験の件数は `suite.json` に従う。省略、失敗、件数違いはエラーになる。`--distribution` で wheel と sdist の中身、再構築、別の作業場所からの CLI と MCP 起動も確認する。
- `--save-dist 新しいディレクトリ名` で検証済みの二つの配布物と版・ハッシュの記録を残せる。`--offline` には Python、実行依存、ビルド依存を取得済みの環境が要る。
- 別の試験版の開発中だけ `--candidate` を使える。この場合、正式な組合せの確認と配布物の保管は行えない。

## 守りたい振る舞い

| 場面 | 期待する結果 | 試験 |
| --- | --- | --- |
| 文脈に応じて参考語を添える | 引用・撤回・未読を区別する。固定した語義を原本どおり返し、引継ぎの内容を変えない | [共通語彙](tests/test_guidance.py) |
| 走り書きを残し、後から別人が解釈する | 登録ごとに別の下書きができる。同じ文面から作者を推定せず、訂正後も初版の原文を読める | [原文と作者](tests/test_free_notes.py) |
| 地図の根拠を訂正する | 目印と印刷に辿り着き、無関係な色校正は含めない。参照候補から先に進まない | [参照元](tests/test_dependents.py) |
| 同じ案名を二人が使い、一人だけ撤回する | 残る発案者と発言 ID が一致する。末尾を確認できないときは現状未確認として返す | [相談](tests/test_consultation.py)・[導入例](tests/test_public_start.py) |
| 古い参照から再開する | 置換済みの中間記録を辿れる。原文を取り出す応答は指定したバイト数を守る | [再開](tests/test_resume_paths.py) |

その他の範囲は[本体の検証案内](https://github.com/mait2355n/continuity-concentrator/blob/main/docs/v1-verification.md)を参照する。未記録の利用や実際の判断の妥当性はこの試験の対象外。

CI は共通語彙の公開版を別途取得し、本体内の固定版と Git の内容を照合する。制作例40件は選択規則の作成にも使ったため、接続の検査に限る。初めて読む文章の精度はこの件数だけでは評価できない。

## 出所

`tests/` と `scripts/` は [移設前の公開版](https://github.com/mait2355n/continuity-concentrator/tree/3a14b53ceee80f22125abe9c0117e3b8007172ed)の試験を引き継ぎ、配布形態と新しい利用例に合わせて拡張した。この移設で新たな利用許諾は設定していない。
