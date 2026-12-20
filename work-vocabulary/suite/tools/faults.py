"""Independent mutation trials. The original library and its build products are never replaced."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PEOPLE = """
open WorkVocabulary
def ed {k : SortKey} (i : Nat) : Edition k := ⟨.ofNat i,.first⟩
def person : Actor := ⟨.ofNat 1,.person⟩
def context : Context := ⟨ed 1,.ofNat 1,.ofNat 1⟩
def src : Source := ⟨ed 1,.identified person,.identified person,"採用"⟩
def original : Provenance :=
  ⟨src.whole (by decide),.identified person,.identified person,.missing,.direct⟩
"""
EVENTS = PEOPLE + """
def topic (i : Nat) : Matter := ⟨context,.proposal (ed i)⟩
def pass (i : Nat) : DecisionEvent := ⟨.ofNat i,topic i,person,original,i,.judge .accept⟩
def correction : DecisionEvent := ⟨.ofNat 2,topic 2,person,original,3,.withdraw (.ofNat 1)⟩
"""
OBS = PEOPLE + """
def s : Scope := ⟨context,.since 0⟩
def k : Atom Nat := ⟨ed 3,0⟩
def note : Claim Nat := ⟨ed 1,s,original,2,.proposal,⟨k,.affirm⟩⟩
def f : Frame Nat := {query := ⟨context,2⟩, knownBy := 2, coverage := .throughEnd, sources := [src], entries := [note]}
"""
# id, source module, one before/after token span, context, control condition.
TRIALS = [
    ('candidate_as_reference','Core','| .candidate => .unresolved','| .candidate => .same',
     'open WorkVocabulary\ndef x : Labelled .work := ⟨"A",⟨.ofNat 1,.first⟩⟩',
     '!sameEdition .candidate x x'),
    ('closed_end','Core','w.stop.all (time < ·)','w.stop.all (time ≤ ·)','open WorkVocabulary',
     '!(Window.untilAt 1 2 (by decide)).contains 2'),
    ('quote_as_direct','Origin','p.voice = .direct ∧ p.passage','p.passage',PEOPLE,
     '!({original with voice := .quotation} : Provenance).directBy person'),
    ('union_as_intersection','Conditions','a.yes || b.yes','a.yes && b.yes','open WorkVocabulary',
     '(Condition.either (.atom true) (.atom false)).eval (fun b => if b then .positive else .missing) = .positive'),
    ('strict_upper','Quantities','measured.amount ≤ t.value.amount','measured.amount < t.value.amount','open WorkVocabulary',
     '(⟨.atMost,⟨3⟩⟩ : Threshold "頁").met ⟨3⟩'),
    ('proposal_as_observation','Claims','c.role ≠ .observation then','c.role = .observation then',OBS,
     'f.support k = .missing'),
    ('partial_as_current','Decisions','if coverage = .partialHistory then .unconfirmed',
     'if coverage = .partialHistory then .accepted',EVENTS,
     '(Review.replay person [pass 1]).verdict .partialHistory (topic 1) = .unconfirmed'),
    ('duplicate_hides_reference','Decisions','duplicates ++ linked ++ clashes','duplicates ++ clashes',EVENTS,
     '(Review.replay person [pass 1, pass 2, correction]).verdict .throughEnd (topic 1) = .held'),
    ('withdraw_all','Decisions','| .withdraw p => xs.filter fun prior => decide (prior.id ≠ p)',
     '| .withdraw _ => []',EVENTS,
     '(Review.replay person [pass 1, pass 2, {correction with id := .ofNat 3, matter := topic 1}]).verdict .throughEnd (topic 2) = .accepted'),
    ('missed_local_gap','Use','else if f.gaps.any (f.related key) || !(f.undecided key).isEmpty then .unconfirmed','else if f.gaps.any (f.related key) || !(f.undecided key).isEmpty then .met',OBS,
     '({f with gaps := [k]} : Frame Nat).finding k = .unconfirmed'),
    ('field_conflict_ignored','Use','then .conflict\n  else if !(f.alternatives key).isEmpty',
     'then .met\n  else if !(f.alternatives key).isEmpty', OBS+"""
def t : Claim Nat := {note with role := .observation}
def t2 : Claim Nat := {t with edition := ed 2, content := ⟨⟨ed 3,1⟩,.affirm⟩}
def ex : Frame Nat := {f with entries := [t,t2], exclusive := [⟨s,original,fun _ => true⟩]}
""", 'ex.finding k = .conflict'),
    ('some_for_every','Allocation','m.population.assess .every','m.population.assess .someMember',
     'open WorkVocabulary\ndef m : Measurements Bool "冊" := ⟨⟨[true,false],by decide,by decide⟩,fun b => some ⟨if b then 2 else 1⟩⟩',
     'm.assess .each ⟨.exactly,⟨2⟩⟩ = .unmet'),
    ('grant_for_other_object','Production','g.verb = a.verb ∧ g.object = a.object ∧ g.scope.applies a.query = true)',
     'g.verb = a.verb ∧ g.scope.applies a.query = true)',PEOPLE+"""
def g : Grant := ⟨person,person,.ofNat 1,ed 1,⟨context,.since 0⟩,original⟩
def act : Action := ⟨person,.ofNat 1,ed 2,⟨context,0⟩⟩
""", '!g.matchesAction person act'),
]


def probe(tmp, idx, name, content, mutated):
    path = tmp/f'Trial{idx}.lean'
    path.write_text(content,encoding='utf-8')
    last_line = len(content.splitlines())
    p = subprocess.run(['lake','env','lean','--json',str(path)],cwd=ROOT,capture_output=True,text=True,timeout=80)
    if p.stderr or (not mutated and (p.returncode or p.stdout.strip())):
        raise ValueError(name+' control: '+(p.stderr+p.stdout)[:500])
    if not mutated:
        return
    # A crash, syntax error, or an unrelated failed proof alone does not count as detection.
    diagnostics = [json.loads(line) for line in p.stdout.splitlines()]
    if p.returncode != 1 or not any(x['severity']=='error' and x['pos']['line']==last_line and
                                     'did not evaluate to' in x['data'] for x in diagnostics):
        raise ValueError(name+' did not fail at the control: '+p.stdout[-600:])


def run():
    subprocess.run(['lake','build','WorkVocabulary'],cwd=ROOT,capture_output=True,check=True,timeout=240)
    passed = []
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        for n,(name,module,old,new,setup,condition) in enumerate(TRIALS):
            original = (ROOT/'WorkVocabulary'/(module+'.lean')).read_text(encoding='utf-8')
            if original.count(old) != 1:
                raise ValueError('mutation site '+name)
            tail = '\n'+setup+'\n#guard '+condition+'\n'
            # No following lines may move the diagnostic off the exact control.
            probe(tmp,n,name,original+tail,False)
            probe(tmp,n,name,original.replace(old,new)+tail,True)
            passed.append(name)
    return {'status':'ok','controls':len(passed),'detected':len(passed),'ids':passed}


if __name__ == '__main__':
    try:
        print(json.dumps(run()))
    except (ValueError,OSError,subprocess.SubprocessError) as e:
        print(json.dumps({'status':'error','reason':str(e)},ensure_ascii=False),file=sys.stderr)
        sys.exit(1)
