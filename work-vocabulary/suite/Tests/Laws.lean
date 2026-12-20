import Walkthrough
open WorkVocabulary Walkthrough
set_option autoImplicit false

/-! 未入力の前提を勝手に成立させる読み、必要条件を逆に使う読みなどの反例。 -/
namespace Tests.Laws
example : ¬ ((⟨.required,.deny⟩ : Norm) = ⟨.forbidden,.affirm⟩) := Norm.no_duty_ne_ban
example : Logic.first.NecessaryFor Logic.two Logic.frontOnly := Logic.one_way.1
example : ¬ Logic.first.SufficientFor Logic.two Logic.frontOnly := Logic.one_way.2
example : Logic.conditional.rule.Valid (fun _ => False) := Logic.valid _
example : ¬ Logic.conditional.rule.consequence.Holds (fun _ => False) := Logic.not_automatic
example (e : Condition Nat) (f : Nat → Finding) (h : e.assess f = .met)
    (ground : ∀ n ∈ e.atoms, (f n).Agrees (n ≤ 4)) :
    e.Holds (fun n => n ≤ 4) := (e.assess_agrees f _ ground).1 h
example (n : Nat) (x : Quantity Counts.Unit.second) :
    Threshold.met ⟨.atMost,⟨n⟩⟩ x ≠ Threshold.met ⟨.below,⟨n⟩⟩ x ↔ x.amount = n := by
  rw [Threshold.upper_difference_iff]
  cases x
  simp
example (e : Condition Notice.Stage) (via : Notice.Stage → Condition Nat) (p : Nat → Prop) :
    (e.expand via).Holds p ↔ e.Holds (fun k => (via k).Holds p) := e.holds_expand via p
example (c : Claim String) (h : Names.openReading.toClaim? = some c) : False := by
  have ne : Names.openReading.toClaim? = none := by decide
  rw [ne] at h
  contradiction
example : Notice.printTask.feeds Notice.nextTask := by
  simp [WorkVocabulary.Task.feeds,WorkVocabulary.Task.dependsOn,Notice.printTask,Notice.nextTask]
example : ¬ Names.brief.Applies (query 1) 10000 := by
  simp [Definition.Applies, Names.brief]
example : Names.letter.Applies (query 1) 10000 := ⟨by decide,Nat.le_refl _⟩
end Tests.Laws
