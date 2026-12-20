import WorkVocabulary.Decisions

/-! 参照先の照合と、矛盾・明示の保留・履歴未完を区別して扱う。 -/
namespace Tests.ReviewRules
open WorkVocabulary
set_option autoImplicit false

private def describe (linked : List Nat) (inactive := false) : List ReviewIssue :=
  Review.priorIssues true linked (fun n => n == 2) inactive

#guard Review.priorIssues false ([] : List Nat) (fun _ => false) false = []
#guard describe [] = [.missingPrior]
#guard describe [2] = []
#guard describe [1] = [.differentMatter]
#guard describe [2] true = [.inactivePrior]
#guard describe [2, 1] true = [.ambiguousPrior, .differentMatter, .inactivePrior]
#guard Review.affectedBy [] ["p"] ["q"] = []
#guard Review.affectedBy [.differentMatter] ["p"] ["q", "p"] = ["p", "q"]

private def decision (votes : List Stance) (disputed := false)
    (coverage := Coverage.throughEnd) : Verdict :=
  Review.resolve coverage disputed fun vote => votes.contains vote

#guard decision [] = .unknown
#guard decision [.accept] = .accepted
#guard decision [.reject] = .rejected
#guard decision [.hold] = .held
#guard decision [.accept, .hold] = .held
#guard decision [.accept, .reject, .hold] = .conflict
#guard decision [.reject, .accept] true = .held
#guard decision [.accept] false .partialHistory = .unconfirmed
#guard decision [.hold] true .partialHistory = .unconfirmed

end Tests.ReviewRules
