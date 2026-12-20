import Walkthrough
open WorkVocabulary Walkthrough
set_option autoImplicit false

/-! 明記した条件に対する期待。日本語ラベルや実行例の表示関数に依存しない。 -/
namespace Tests.Scenarios

section Identity
open Walkthrough.Names
#guard Version.ofNat? 0 = none
#guard Version.ofNat? 1 = some .first
#guard alias.identity = .same
#guard sameEdition .ref full short
#guard identify .ref full revised = .same
#guard !sameEdition .ref full revised
#guard identify .ref full copy = .mismatch
#guard identify .derivedFrom full copy = .distinct
#guard identify .derivedFrom full short = .mismatch
#guard identify .candidate full short = .unresolved
#guard (Population.byTarget? [full,short]).isNone
#guard (Population.byTarget? [full,revised]).isSome
#guard fragment.map (·.literal) = some "隣"
#guard openReading.unresolved = [.scope,.subject]
#guard openReading.toClaim?.isNone
#guard ({openReading with scope := .identified (scope 1)} : Reading String).toClaim?.isNone
#guard ({openReading with scope := .identified (scope 1), subject := .identified (ed 31)} :
  Reading String).toClaim?.map (·.role) = some .question
#guard second.map (·.first) = some 3
#guard repeated.passage.source.locate 2 4 "採用" = none
#guard repeated.passage.source.locate 0 0 "" = none
#guard repeated.passage.source.locate 0 20 "採用" = none
#guard byAI.originator = .identified human ∧ byAI.formulator = .identified ai
#guard !byAI.directBy human
#guard onLimit 9999 = (some true,some true)
#guard onLimit 10000 = (some false,some true)
#guard onLimit 10001 = (some false,some false)
#guard brief.reviewAt (query 1) human [History.term] .throughEnd = some .accepted
#guard letter.reviewAt (query 1) human [History.term] .throughEnd = some .unknown
#guard brief.reviewAt (query 2) human [History.term] .throughEnd = none
#guard brief.reviewAt (query 1 0) human [History.term] .throughEnd = some .unknown
#guard brief.reviewAt (query 1) human [History.term] .partialHistory = some .unconfirmed
end Identity

section Decision
open Walkthrough.History
#guard state [] = .unknown
#guard state [] .partialHistory = .unconfirmed
#guard state [first] = .accepted
#guard state [reject] = .rejected
#guard state [hold] = .held
#guard state [first,reject] = .conflict
#guard state [first,hold] = .held
#guard state [reject,hold] = .held
#guard state [first,reject,hold] = .conflict
#guard state [first,undo] = .unknown
#guard state [first,again,undo] = .accepted
#guard state [first,patch] = .held
#guard state [first,reject,undo] = .rejected
#guard state [first,reject,undo] .partialHistory = .unconfirmed
#guard state [wording] = .unknown
#guard state [History.term] = .unknown
#guard state [undo] = .held
#guard state [first,undo,{undo with id := .ofNat 6}] = .held
#guard state [first,{again with time := 0}] = .held
#guard state [{first with origin := {first.origin with voice := .quotation}}] = .unknown
#guard state [{first with author := ai}] = .unknown
#guard state [{reject with author := ai,time := 500,id := first.id},first] = .accepted
#guard state [{first with matter := ⟨ctx 2,.proposal (ed 7)⟩}] = .unknown
#guard state [{first with matter := ⟨ctx 1,.proposal (ed 7 Version.first.next)⟩}] = .unknown
#guard state [{first with matter := ⟨ctx 1,.delivery (ed 1)⟩}] = .unknown
#guard (Review.replay ai [{first with author := ai, origin := Names.byAI}]).live.isEmpty
#guard (Review.asOf human [first,undo] 2).verdict .throughEnd (matter 7) = .accepted
#guard (Review.asOf human [first,undo] 3).verdict .throughEnd (matter 7) = .unknown
#guard mixed.verdict .throughEnd (matter 7) = .held
#guard mixed.verdict .throughEnd (matter 8) = .held
#guard mixed.verdict .throughEnd (matter 9) = .accepted
#guard mixed.trail.getLast?.map (·.findings) = some [.duplicateId,.differentMatter]
#guard mixed.trail.length = 4
#guard (Review.replay human [first,again,undo]).live.map (·.id) = [again.id]
#guard (Review.replay human [first,patch]).live.map (·.id) = [patch.id]
#guard (Review.replay human [first,patch,{undo with id := .ofNat 12,act := .withdraw patch.id}]).live.isEmpty
def rewritten := {other with origin := direct 101 human "案8を採る。" (by decide)}
#guard state [first,rewritten] = .held
#guard (Review.replay human [first,rewritten]).verdict .throughEnd (matter 8) = .held
end Decision

section Observations
open Walkthrough.Notice
#guard origin.applies (query 2)
#guard !origin.applies (query 3)
#guard routes.left.idea.val.origin.originator = .identified human
#guard routes.right.idea.val.origin.originator = .identified ai
#guard reported.finding time = .missing
#guard reported.exclude textSpec.val = some .notObservation
#guard reported.exclude assumed = some .notObservation
#guard delayed.finding time = .missing
#guard ({delayed with knownBy := 12} : Frame Feature).finding time = .met
#guard incomplete.finding time = .missing
#guard incomplete.finding date = .met
#guard complete.finding time = .met
#guard unfinished.finding time = .unconfirmed
#guard conflict.finding time = .conflict
#guard conflict.finding date = .met
#guard (conflict.explain time).supporting = [observedTime]
#guard (conflict.explain time).opposing = [noTime]
#guard (frame 2 [noTime]).finding time = .unmet
#guard (frame 2 [{observedTime with origin := {observedTime.origin with voice := .quotation}}]).finding time = .missing
#guard ({complete with sources := []} : Frame Feature).finding time = .unconfirmed
#guard (frame 2 [observedDate,{observedTime with edition := observedDate.edition}]).finding date = .unconfirmed
#guard criterion.evaluate incomplete = some .missing
#guard criterion.evaluate conflict = some .conflict
#guard criterion.evaluate complete = some .met
#guard criterion.evaluate forOther = none
#guard criterion.evaluate laterVersion = none
#guard criterion.evaluate localGap = some .unconfirmed
#guard onlyDate.evaluate localGap = some .met
#guard (due.expand stageEvidence).atoms = [date,time,key .checked]
#guard (due.expand stageEvidence).assess onRecord.finding = .conflict
#guard Finding.either .conflict .missing = .conflict
#guard Finding.either .conflict .met = .met
#guard Finding.both .conflict .unmet = .unmet
#guard Finding.neg .missing = .missing
#guard Logic.day.effective.assess (Logic.normal .missing) = .missing
#guard Logic.day.effective.assess (Logic.normal .unmet) = .met
#guard Logic.day.effective.assess (Logic.normal .met) = .unmet
end Observations

section Measurements
open Walkthrough.Counts
#guard distribution copies = (.unmet,.met)
#guard distribution (bulbs (some ⟨0⟩)) = (.unmet,.met)
#guard (bulbs none).total.isNone
#guard (bulbs (some ⟨0⟩)).total = some ⟨4⟩
#guard rooms.assess .every occupied = .unmet
#guard rooms.assess .someMember occupied = .met
#guard rooms.assess .noMember occupied = .unmet
#guard rooms.assess .noMember (fun _ => .missing) = .missing
#guard (Population.fromList? (K := Nat) []).isNone
#guard (Population.fromList? [0,0]).isNone
#guard within.assess none = none
#guard within.assess (some ⟨0⟩) = some true
#guard within.assess (some ⟨300⟩) = some true
#guard shorter.assess (some ⟨300⟩) = some false
end Measurements

section Exclusive
open Walkthrough.Timing
#guard cutoff.evaluate conflict 17 = some .conflict
#guard cutoff.evaluate conflict 18 = some .conflict
#guard cutoff.evaluate separate 17 = some .met
#guard cutoff.evaluate separate 18 = some .unmet
#guard cutoff.evaluate (frame 3 [opening,laterShow]) (17 : Nat) = some .missing
#guard cutoff.evaluate (frame 4 [at17]) (17 : Nat) = none
#guard (cutoff.readings conflict).map (·.content.atom.property.value) = [17,18]
#guard limited.applies (query 3 9)
#guard !(limited.applies (query 3 8))
#guard !(limited.applies (query 3 12))

-- 一つに限る根拠を添えた場合。用意していない取決めは推測しない。
#guard publishes17.evaluate conflict = some .met
#guard publishes17.evaluate checked = some .conflict
#guard publishes17.evaluate separateChecked = some .met
#guard (checked.explain (cutoff.key 17)).supporting = [at17]
#guard (checked.explain (cutoff.key 17)).opposing = [at18]
#guard (checked.explain (cutoff.key 17)).rules = [cutoff.origin]
#guard !publishTask.ready checked human [grant]
#guard publishTask.ready separateChecked human [grant]
#guard result17 checked = .unresolved .conflict
#guard result17 separateChecked = .passed
#guard (cutoff.bind (frame 3 [at17,at18,opening])).finding opening.content.atom = .met
#guard (cutoff.bind (frame 3 [at17,at18,laterShow])).finding laterShow.content.atom = .met
#guard publishes17.evaluate {separateChecked with gaps := [cutoff.key 18]} = some .unconfirmed
#guard publishes17.evaluate {separateChecked with gaps := [laterShow.content.atom]} = some .met
#guard publishes17.evaluate {separateChecked with gaps := [opening.content.atom]} = some .met
#guard publishes17.evaluate (({cutoff with scope := scope 4} : UniqueField Field).bind conflict) = some .met


#guard publishes17.dependencies checked = [cutoff.key 17,cutoff.key 18]
#guard publishes17.dependencies separateChecked = [cutoff.key 17]
#guard publishTask.dependenciesAt checked = [sessionA]

end Exclusive

section Production
open Walkthrough.Notice
#guard printTask.ready complete human [permission]
#guard !printTask.ready complete human []
#guard !printTask.ready incomplete human [permission]
#guard !printTask.ready conflict human [permission]
#guard !printTask.ready complete editor [permission]
#guard !permission.matchesAction human {printAction with object := mapPart}
#guard !permission.matchesAction human {printAction with agent := ai}
#guard !permission.matchesAction human {printAction with verb := .ofNat 5}
#guard !permission.matchesAction human {printAction with query := query 3}
#guard !permission.matchesAction human {printAction with object := ed 42 Version.first.next}
#guard !({permission with origin := {permission.origin with voice := .quotation}} : Grant).matchesAction human printAction
#guard done.corresponds printTask
#guard !done.corresponds nextTask
#guard nextTask.dependsOn.contains printTask.output
#guard inspect complete = .passed
#guard inspect incomplete = .unresolved .missing
#guard inspect conflict = .unresolved .conflict
#guard inspect forOther = .outside
#guard Inspection.result sheet criterion none = .notRun
#guard Inspection.result printed criterion (some (examine complete)) = .different
#guard Inspection.result sheet onlyDate (some (examine complete)) = .different
#guard inspect (frame 2 [observedDate,noTime]) = .failed
def fallback : Criterion Feature :=
  ⟨ed 3,scope 2,criterion.origin,.either (.atom ⟨mapPart,.dated⟩) (.atom date)⟩
def objectCheck : Inspection Feature :=
  ⟨mapPart,fallback,complete,criterion.origin,⟨⟨mapPart,.dated⟩,by decide,rfl⟩⟩
#guard fallback.evaluate complete = some .met
#guard Inspection.result mapPart fallback (some objectCheck) = .noBasis
end Production
end Tests.Scenarios
