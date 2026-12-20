import Starter

namespace Starter
open WorkVocabulary
set_option autoImplicit false

example : short.Applies now 9999 := ⟨by decide,Nat.lt_succ_self 9999⟩
example : ¬ short.Applies now 10000 := by simp [Definition.Applies,short]
example : ({short with preferred := "短い作品"} : Definition Nat).Applies now 9999 :=
  (short.rename_keeps_meaning _ _ _).mpr ⟨by decide,Nat.lt_succ_self 9999⟩

#guard short.reviewAt now author [] .throughEnd = some .unknown
#guard short.reviewAt now author [] .partialHistory = some .unconfirmed
#guard short.reviewAt ⟨{catalog with purpose := .ofNat 2},1⟩ author [] .throughEnd = none

end Starter
