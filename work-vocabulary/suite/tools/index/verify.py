"""python3 -B verify.py [CATALOG_JSON EXAMPLES_JSON OUTPUT_HTML]

引数なしでは同梱の語彙索引を検査する。指定のHTMLを上書きしない。
生成時はPythonのみ、表示の照合にはNode.jsとChromeまたはChromiumも使う。
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from build import HERE, inputs, render, require


def chrome_path():
    paths = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
             "/Applications/Chromium.app/Contents/MacOS/Chromium",
             "google-chrome", "chromium", "chromium-browser"]
    return next((shutil.which(name) for name in paths if shutil.which(name)), None)


def verify(args, result):
    require(len(args) in (0, 3), __doc__)
    with tempfile.TemporaryDirectory(dir=HERE) as temp:
        folder = Path(temp)
        if args:
            catalog, examples, output = map(Path, args)
        else:
            guide = HERE.parents[1] / "guide"
            catalog, examples = guide / "catalog.json", guide / "examples.json"
            output = guide / "index.html"
        version, entries, cases = inputs(catalog, examples)
        data = output.read_bytes()
        require(data == render(version, entries, cases).encode("utf-8"),
                "入力または雛形とHTMLが一致しない。生成し直して照合すること。")
        result.update(source="provided" if args else "bundled", version=version,
                      terms=len(entries), cases=len(cases), sha256=hashlib.sha256(data).hexdigest())
        # 一致を確認したバイト列だけを隔離先で開く。外部のファイル名や閲覧履歴に依存しない。
        copy = folder / "index.html"
        copy.write_bytes(data)
        node, chrome = shutil.which("node"), chrome_path()
        result["prerequisites"] = {"node": bool(node), "chrome_or_chromium": bool(chrome)}
        result["launch"] = "not_attempted"
        require(node and chrome, "表示の照合にはNode.jsとChromeまたはChromiumが必要。")
        env = dict(os.environ, HOME=temp, TMPDIR=temp)
        result["launch"] = "unconfirmed"
        run = subprocess.run([node, str(HERE / "check.mjs"), chrome, temp, copy.as_uri()],
                             input=json.dumps({"entries": entries, "cases": cases}, ensure_ascii=False),
                             env=env, text=True, capture_output=True, timeout=80)
        require(run.stdout, run.stderr.strip() or "表示の照合結果がない。")
        checks = json.loads(run.stdout)
        result.update(checks)
        require(run.returncode == 0 and checks.get("launch") == "ok" and checks.get("views"),
                checks.get("error") or run.stderr or "ブラウザ照合に失敗。")
        result["status"] = "ok"


if __name__ == "__main__":
    report = {"status": "error"}
    try:
        verify(sys.argv[1:], report)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(report, ensure_ascii=False))
