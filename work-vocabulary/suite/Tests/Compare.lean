import WorkVocabulary.Decisions

/-! 別途用意した人工の対照例。原文の位置と内容を確かめてから、明示された出来事だけを再生する。 -/
namespace Tests.Compare
open WorkVocabulary
set_option autoImplicit false

def reference (link : Link) (a b : Labelled .entity) (identity : Identity) (edition : Bool) : Bool :=
  decide (identify link a b = identity ∧ sameEdition link a b = edition)

private def owner : Actor := ⟨.ofNat 0, .person⟩
private def context : Context := ⟨⟨.ofNat 0, .first⟩, .ofNat 0, .ofNat 0⟩
private def matter (id : Nat) : Matter := ⟨context, .proposal ⟨.ofNat id, .first⟩⟩

structure Mark where
  id : Nat
  proposal : Nat
  act : DecisionAct
  start : Nat
  stop : Nat
  literal : String

private def event (s : Source) (m : Mark) : Option DecisionEvent := do
  let piece ← s.locate m.start m.stop m.literal
  let p : Provenance := ⟨piece, .identified owner, .identified owner, .missing, .direct⟩
  return ⟨.ofNat m.id, matter m.proposal, owner, p, m.id, m.act⟩

private def ids (xs : List DecisionEvent) : List (WorkVocabulary.Id .decision) :=
  xs.reverse.map (·.id)

/-- 現在の結論、既読範囲での結論、有効な判断の全番号と対象別の番号を別々に照合。 -/
def decisions (text : String) (marks : List Mark) (subject : Nat) (coverage : Coverage)
    (expected inPrefix : Verdict) (remaining relevant : List Nat) : Bool :=
  let s : Source := ⟨⟨.ofNat 0, .first⟩, .identified owner, .identified owner, text⟩
  match marks.mapM (event s) with
  | none => false
  | some events =>
    let r := Review.replay owner events
    let m := matter subject
    r.trail.all (·.issue.isNone) &&
    decide (r.verdict coverage m = expected ∧ r.verdict .throughEnd m = inPrefix ∧
      ids r.live = remaining.map WorkVocabulary.Id.ofNat ∧
      ids (r.effective m) = relevant.map WorkVocabulary.Id.ofNat)

end Tests.Compare
