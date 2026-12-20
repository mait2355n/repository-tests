"""Offline verification. Run in the package with Python 3.9+ and Lean 4.36.0 already installed."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from tools.guide import ROOT, GUIDE, declarations, render, load
from tools.index.build import inputs as read_index, render as render_index


def check(ok, why):
    if not ok:
        raise ValueError(why)


def call(argv, cwd=ROOT, success=True):
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=240)
    check((p.returncode == 0) == success, f'{argv[0]} exited {p.returncode}\n'+(p.stdout+p.stderr)[:740]+'\n'+(p.stdout+p.stderr)[-540:])
    return p.stdout if success else p.stdout+p.stderr


def count(path, prefix):
    return sum(line.startswith(prefix) for line in (ROOT/path).read_text(encoding='utf-8').splitlines())


def inspect_proofs(directory):
    names, theorems = declarations()
    sources = [*ROOT.glob('*.lean'), *ROOT.glob('WorkVocabulary/*.lean'), *ROOT.glob('Tests/*.lean')]
    for p in sources:
        check(not re.search(r'\b(sorry|sorryAx|admit|axiom|unsafe|native_decide|implemented_by)\b',
                            p.read_text(encoding='utf-8')), 'unchecked declaration or proof in ' + p.name)
    target = directory/'Foundations.lean'
    target.write_text('import WorkVocabulary\n'+
                      ''.join('#print axioms '+n+'\n' for n in theorems), encoding='utf-8')
    out = call(['lake','env','lean',str(target)])
    observed = {}
    for line in out.splitlines():
        x = re.fullmatch(r"'([^']+)' (?:does not depend on any axioms|depends on axioms: \[([^]]*)\])", line)
        check(x is not None and x[1] not in observed, line)
        observed[x[1]] = [] if not x[2] else x[2].split(', ')
    check(len(theorems) >= 104 and sorted(observed) == sorted(theorems), 'missing proof report')
    used = set(ax for group in observed.values() for ax in group)
    check(used <= {'propext','Classical.choice','Quot.sound'}, 'unexpected axiom '+str(used))
    return {'theorems':len(theorems), 'axioms':sorted(used),
            'declarations_sha256':hashlib.sha256(json.dumps(observed,sort_keys=True).encode()).hexdigest()}


def input_types(directory):
    # Each negative is paired with an otherwise identical, well-typed control.
    trials = [
        ('units', 'def duration : Quantity "秒" := (⟨7⟩ : Quantity "秒")', 'Quantity "秒")', 'Quantity "頁")'),
        ('identifier', 'def cancel := DecisionAct.withdraw (.ofNat 1 : WorkVocabulary.Id .decision)', '.decision)', '.proposal)'),
        ('role', 'def asked : Request Notice.Feature := Notice.requested', 'Notice.requested', 'Notice.layout'),
        ('authority', 'def r := Review.step human (Review.replay human []) History.first', 'step human', 'step ai'),
        ('scope', 'def q : Query := query 1', 'query 1', 'scope 1'),
        ('permission', 'def permission : Grant := Notice.permission', 'Notice.permission', 'History.first'),
        ('uncertainty', 'def signer : Actor := human', ':= human', ':= (Known.candidate human)'),
        ('meaning', 'def c : Claim Notice.Feature := Notice.observedDate', 'Claim Notice.Feature', 'Claim Nat')]
    common = 'import Walkthrough\nopen WorkVocabulary Walkthrough\nset_option autoImplicit false\n'
    target = directory/'Kind.lean'
    target.write_text(common+'\n'.join(case[1] for case in trials)+'\n', encoding='utf-8')
    call(['lake','env','lean','-DwarningAsError=true',str(target)])
    bad = []
    for key, original, old, new in trials:
        check(original.count(old)==1, key)
        bad.append(original.replace(old,new))
    target.write_text(common+'\n'.join(bad)+'\n', encoding='utf-8')
    out = call(['lake','env','lean','--json',str(target)], success=False)
    rows = [json.loads(line) for line in out.splitlines()]
    errors = {e['pos']['line']:e['data'] for e in rows if e['severity']=='error'}
    check(set(errors)==set(range(4,len(trials)+4)) and len(rows)==len(trials), out[:1450])
    for i,(key,_,_,_) in enumerate(trials,4):
        check('type mismatch' in errors[i].lower(), (key, errors[i]))
    return [row[0] for row in trials]


def documents():
    for name,exe in [('catalog','vocab_catalog'),('examples','vocab_examples')]:
        out = call([str(ROOT/'.lake/build/bin'/exe)])
        check(out.encode() == (GUIDE/(name+'.json')).read_bytes(), 'stale '+name+'.json')
    version, terms, scenes = read_index(GUIDE/'catalog.json',GUIDE/'examples.json')
    check((terms,scenes)==load(), 'guide input mismatch')
    expected = json.loads((ROOT/'expectations.json').read_text(encoding='utf-8'))
    published = json.loads((GUIDE/'catalog.json').read_text(encoding='utf-8'))
    published.pop('version')
    payload = json.dumps(published, sort_keys=True, ensure_ascii=False).encode()
    check(hashlib.sha256(payload).hexdigest() == expected['catalog_without_version'], 'term definitions changed')
    check(hashlib.sha256((GUIDE/'examples.json').read_bytes()).hexdigest() == expected['examples'], 'example results changed')
    check(version==expected['package_version'] and f'version = "{version}"' in (ROOT/'lakefile.toml').read_text(encoding='utf8'), 'version')
    check(len(terms)==len({t['symbol'] for t in terms})==len({t['term'] for t in terms})==110, 'term identity')
    check(len(scenes)==40 and len(set(t['group'] for t in terms))==9, 'catalog scope')
    check({k for c in scenes for k in c['terms']} == {t['key'] for t in terms}, 'orphan term')
    src = (ROOT/'Catalog.lean').read_text(encoding='utf-8')
    check(re.findall(r'``(WorkVocabulary\.[\w.?]+)',src)==[x['symbol'] for x in terms], 'name resolution')
    for name, expected in render(terms,scenes).items():
        check((GUIDE/name).read_bytes()==expected.encode(), 'stale '+name)
    html = render_index(version,terms,scenes).encode()
    check((GUIDE/'index.html').read_bytes()==html, 'stale guide/index.html')
    return dict(version=version,entries=len(terms),examples=len(scenes),
                groups=len(set(t['group'] for t in terms)),all_linked=True,html_sha256=hashlib.sha256(html).hexdigest())


def verify():
    check(not sys.argv[1:], 'usage: python3 -B verify.py')
    lean = call(['lean','--version']).strip()
    check('version 4.36.0,' in lean,lean)
    build = call(['lake','build'])
    # Lean warnings are errors in lakefile.toml. Keep toolchain diagnostics visible separately.
    notes = [line.strip() for line in build.splitlines() if 'warning:' in line]
    known = 'ld64.lld: warning: directory not found for option -L/usr/local/lib'
    check(all(line == known for line in notes), notes)
    with tempfile.TemporaryDirectory() as tmp:
        proofs = inspect_proofs(Path(tmp))
        kinds = input_types(Path(tmp))
    counts = dict(shared_review=count('Tests/ReviewRules.lean','#guard '),
                  scenarios=count('Tests/Scenarios.lean','#guard '),
                  independent=count('Tests/External.lean','#guard '),
                  laws=count('Tests/Laws.lean','example '),
                  starter=count('Tests/StarterExamples.lean','#guard ')+count('Tests/StarterExamples.lean','example '))
    check(counts['shared_review']==17 and counts['scenarios']>=173 and counts['independent']==38 and counts['laws']>=12 and counts['starter']==6, counts)
    return dict(status='ok',lean=lean,linker_notes=notes,checks=counts,proofs=proofs,type_errors_expected=kinds,guide=documents())


if __name__ == '__main__':
    try:
        print(json.dumps(verify(), ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
        print(json.dumps(dict(status='error', reason=str(e)), ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
