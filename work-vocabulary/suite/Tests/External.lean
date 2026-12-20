import Tests.Compare

/-! 04 と 07 の固定問題から生成した照合。原文からの抽出試験は含まない。 -/
open WorkVocabulary Tests.Compare
set_option autoImplicit false

-- design_alias
#guard reference .ref ⟨"基板・端子配置図", ⟨.ofNat 0, ⟨1, by decide⟩⟩⟩ ⟨"J1 配置図", ⟨.ofNat 0, ⟨1, by decide⟩⟩⟩ .same true

-- design_revision
#guard reference .ref ⟨"基板・端子配置図", ⟨.ofNat 0, ⟨1, by decide⟩⟩⟩ ⟨"J1 配置図", ⟨.ofNat 0, ⟨2, by decide⟩⟩⟩ .same false

-- design_proposed
#guard reference .candidate ⟨"基板・端子配置図", ⟨.ofNat 0, ⟨1, by decide⟩⟩⟩ ⟨"J1 配置図", ⟨.ofNat 0, ⟨1, by decide⟩⟩⟩ .unresolved false

-- design_branch
#guard reference .derivedFrom ⟨"基板・端子配置図", ⟨.ofNat 1, ⟨1, by decide⟩⟩⟩ ⟨"基板・端子配置図", ⟨.ofNat 0, ⟨1, by decide⟩⟩⟩ .distinct false

-- book_exact
#guard reference .ref ⟨"潮の手引", ⟨.ofNat 20, ⟨3, by decide⟩⟩⟩ ⟨"潮の手引", ⟨.ofNat 20, ⟨3, by decide⟩⟩⟩ .same true

-- book_old_copy
#guard reference .ref ⟨"潮の手引", ⟨.ofNat 20, ⟨3, by decide⟩⟩⟩ ⟨"潮の手引", ⟨.ofNat 20, ⟨2, by decide⟩⟩⟩ .same false

-- book_possible
#guard reference .candidate ⟨"潮の手引", ⟨.ofNat 20, ⟨3, by decide⟩⟩⟩ ⟨"潮の手引", ⟨.ofNat 20, ⟨3, by decide⟩⟩⟩ .unresolved false

-- book_adaptation
#guard reference .derivedFrom ⟨"こども版 潮の手引", ⟨.ofNat 21, ⟨1, by decide⟩⟩⟩ ⟨"潮の手引", ⟨.ofNat 20, ⟨3, by decide⟩⟩⟩ .distinct false

-- exhibit_rename
#guard reference .ref ⟨"岬の朝", ⟨.ofNat 30, ⟨2, by decide⟩⟩⟩ ⟨"朝の岬", ⟨.ofNat 30, ⟨2, by decide⟩⟩⟩ .same true

-- exhibit_revision
#guard reference .ref ⟨"岬の朝", ⟨.ofNat 30, ⟨2, by decide⟩⟩⟩ ⟨"朝の岬", ⟨.ofNat 30, ⟨3, by decide⟩⟩⟩ .same false

-- exhibit_possible
#guard reference .candidate ⟨"朝の岬", ⟨.ofNat 31, ⟨2, by decide⟩⟩⟩ ⟨"朝の岬", ⟨.ofNat 30, ⟨2, by decide⟩⟩⟩ .unresolved false

-- exhibit_replica
#guard reference .derivedFrom ⟨"朝の岬", ⟨.ofNat 31, ⟨2, by decide⟩⟩⟩ ⟨"朝の岬", ⟨.ofNat 30, ⟨2, by decide⟩⟩⟩ .distinct false

-- study_spelling
#guard reference .ref ⟨"聞き取りガイド", ⟨.ofNat 40, ⟨1, by decide⟩⟩⟩ ⟨"聞き取りガイド", ⟨.ofNat 40, ⟨1, by decide⟩⟩⟩ .same true

-- study_revision
#guard reference .ref ⟨"聞き取りガイド", ⟨.ofNat 40, ⟨1, by decide⟩⟩⟩ ⟨"聞き取りガイド", ⟨.ofNat 40, ⟨10, by decide⟩⟩⟩ .same false

-- study_possible
#guard reference .candidate ⟨"聞取手引", ⟨.ofNat 42, ⟨2, by decide⟩⟩⟩ ⟨"聞き取りガイド", ⟨.ofNat 40, ⟨1, by decide⟩⟩⟩ .unresolved false

-- study_fork
#guard reference .derivedFrom ⟨"聞き取りガイド", ⟨.ofNat 41, ⟨1, by decide⟩⟩⟩ ⟨"聞き取りガイド", ⟨.ofNat 40, ⟨1, by decide⟩⟩⟩ .distinct false

-- receipt_a
#guard decisions "注文端末の要求書の件。朝、私は領収書を再発行できるようにする案7を採用した。昼には同じ案7を不採用と記した。取り消すのは朝の採用だけだ。"
  [⟨0, 7, .judge .accept, 0, 38, "注文端末の要求書の件。朝、私は領収書を再発行できるようにする案7を採用した。"⟩,
   ⟨1, 7, .judge .reject, 38, 54, "昼には同じ案7を不採用と記した。"⟩,
   ⟨2, 7, .withdraw (.ofNat 0), 54, 68, "取り消すのは朝の採用だけだ。"⟩]
  7 .throughEnd .rejected .rejected [1] [1]

-- receipt_b
#guard decisions "注文端末の要求書の件。朝、私は領収書を再発行できるようにする案7を採用した。昼には同じ案7を不採用と記した。取り消すのは昼の不採用だけだ。"
  [⟨0, 7, .judge .accept, 0, 38, "注文端末の要求書の件。朝、私は領収書を再発行できるようにする案7を採用した。"⟩,
   ⟨1, 7, .judge .reject, 38, 54, "昼には同じ案7を不採用と記した。"⟩,
   ⟨2, 7, .withdraw (.ofNat 1), 54, 69, "取り消すのは昼の不採用だけだ。"⟩]
  7 .throughEnd .accepted .accepted [0] [0]

-- slip_a
#guard decisions "出荷票の仕様を詰めたとき、午前中に私は控えを二枚印刷する案3を退けた。午後の欄には同じ案3を採ると書いた。午前の判断は撤回していない。"
  [⟨0, 3, .judge .reject, 0, 35, "出荷票の仕様を詰めたとき、午前中に私は控えを二枚印刷する案3を退けた。"⟩,
   ⟨1, 3, .judge .accept, 35, 53, "午後の欄には同じ案3を採ると書いた。"⟩]
  3 .throughEnd .conflict .conflict [0, 1] [0, 1]

-- slip_b
#guard decisions "出荷票の仕様を詰めたとき、午前中に私は控えを二枚印刷する案3を退けた。午後の欄には同じ案3を採ると書いた。午前の判断は撤回する。"
  [⟨0, 3, .judge .reject, 0, 35, "出荷票の仕様を詰めたとき、午前中に私は控えを二枚印刷する案3を退けた。"⟩,
   ⟨1, 3, .judge .accept, 35, 53, "午後の欄には同じ案3を採ると書いた。"⟩,
   ⟨2, 3, .withdraw (.ofNat 0), 53, 64, "午前の判断は撤回する。"⟩]
  3 .throughEnd .accepted .accepted [1] [1]

-- rail_a
#guard decisions "回廊の設計書で、私は手すりを木にする案6を採った。見積りを見て、案6を不採用とも書いた。それから足元灯を埋め込む案1を採った。撤回するのは照明の採用だけ。"
  [⟨0, 6, .judge .accept, 0, 25, "回廊の設計書で、私は手すりを木にする案6を採った。"⟩,
   ⟨1, 6, .judge .reject, 25, 44, "見積りを見て、案6を不採用とも書いた。"⟩,
   ⟨2, 1, .judge .accept, 44, 63, "それから足元灯を埋め込む案1を採った。"⟩,
   ⟨3, 1, .withdraw (.ofNat 2), 63, 77, "撤回するのは照明の採用だけ。"⟩]
  6 .throughEnd .conflict .conflict [0, 1] [0, 1]

-- rail_b
#guard decisions "回廊の設計書で、私は手すりを木にする案6を採った。見積りを見て、案6を不採用とも書いた。それから足元灯を埋め込む案1を採った。撤回するのは手すりの不採用だけ。"
  [⟨0, 6, .judge .accept, 0, 25, "回廊の設計書で、私は手すりを木にする案6を採った。"⟩,
   ⟨1, 6, .judge .reject, 25, 44, "見積りを見て、案6を不採用とも書いた。"⟩,
   ⟨2, 1, .judge .accept, 44, 63, "それから足元灯を埋め込む案1を採った。"⟩,
   ⟨3, 6, .withdraw (.ofNat 1), 63, 79, "撤回するのは手すりの不採用だけ。"⟩]
  6 .throughEnd .accepted .accepted [0, 2] [0]

-- slides_a
#guard decisions "「発表の冒頭には、私は案2の写真を使うことに決めた。結びを年表にする案5は判断を保留する。」（記録はここまで。末尾まで確認済み）"
  [⟨0, 2, .judge .accept, 0, 26, "「発表の冒頭には、私は案2の写真を使うことに決めた。"⟩,
   ⟨1, 5, .judge .hold, 26, 46, "結びを年表にする案5は判断を保留する。」"⟩]
  5 .throughEnd .held .held [0, 1] [1]

-- slides_b
#guard decisions "「発表の冒頭には、私は案2の写真を使うことに決めた。結びを年表にする案5は判断を保留する。」（この先は未確認）"
  [⟨0, 2, .judge .accept, 0, 26, "「発表の冒頭には、私は案2の写真を使うことに決めた。"⟩,
   ⟨1, 5, .judge .hold, 26, 46, "結びを年表にする案5は判断を保留する。」"⟩]
  5 .partialHistory .unconfirmed .held [0, 1] [1]

-- walk_a
#guard decisions "夜の町歩きの企画書には、案0として「雨なら商店街を回る」と私が提案した。採るかどうかは、まだ何も言っていない。"
  []
  0 .throughEnd .unknown .unknown [] []

-- walk_b
#guard decisions "夜の町歩きの企画書には、案0として「雨なら商店街を回る」と私が提案した。雨天時の行程にはこの案を採用する。"
  [⟨0, 0, .judge .accept, 36, 53, "雨天時の行程にはこの案を採用する。"⟩]
  0 .throughEnd .accepted .accepted [0] [0]

-- gallery_a
#guard decisions "陶器展の展示計画で、私が最初に通したのは案7の平積み展示だ。ところが、同じ平積み案に私が「不採用」とも書き込んだ。引っ込めるのは最初に通した判断だけだ。"
  [⟨0, 7, .judge .accept, 0, 30, "陶器展の展示計画で、私が最初に通したのは案7の平積み展示だ。"⟩,
   ⟨1, 7, .judge .reject, 30, 57, "ところが、同じ平積み案に私が「不採用」とも書き込んだ。"⟩,
   ⟨2, 7, .withdraw (.ofNat 0), 57, 76, "引っ込めるのは最初に通した判断だけだ。"⟩]
  7 .throughEnd .rejected .rejected [1] [1]

-- gallery_b
#guard decisions "陶器展の展示計画で、私が最初に通したのは案7の平積み展示だ。ところが、同じ平積み案に私が「不採用」とも書き込んだ。引っ込めるのは後から付けた不採用の判断だけだ。"
  [⟨0, 7, .judge .accept, 0, 30, "陶器展の展示計画で、私が最初に通したのは案7の平積み展示だ。"⟩,
   ⟨1, 7, .judge .reject, 30, 57, "ところが、同じ平積み案に私が「不採用」とも書き込んだ。"⟩,
   ⟨2, 7, .withdraw (.ofNat 1), 57, 80, "引っ込めるのは後から付けた不採用の判断だけだ。"⟩]
  7 .throughEnd .accepted .accepted [0] [0]

-- soup_a
#guard decisions "献立表の汁物には、私は案9の豆のスープを採用した。夕方の会議でも改めて採決に臨み、私自身が案9を採用すると決めた。最初の採用は取り消す。夕方の決定はそのままにする。"
  [⟨0, 9, .judge .accept, 0, 25, "献立表の汁物には、私は案9の豆のスープを採用した。"⟩,
   ⟨1, 9, .judge .accept, 25, 57, "夕方の会議でも改めて採決に臨み、私自身が案9を採用すると決めた。"⟩,
   ⟨2, 9, .withdraw (.ofNat 0), 57, 68, "最初の採用は取り消す。"⟩]
  9 .throughEnd .accepted .accepted [1] [1]

-- soup_b
#guard decisions "献立表の汁物には、私は案9の豆のスープを採用した。夕方の会議でも改めて採決に臨み、私自身が案9を採用すると決めた。最初の採用は取り消す。夕方の決定も取り消す。"
  [⟨0, 9, .judge .accept, 0, 25, "献立表の汁物には、私は案9の豆のスープを採用した。"⟩,
   ⟨1, 9, .judge .accept, 25, 57, "夕方の会議でも改めて採決に臨み、私自身が案9を採用すると決めた。"⟩,
   ⟨2, 9, .withdraw (.ofNat 0), 57, 68, "最初の採用は取り消す。"⟩,
   ⟨3, 9, .withdraw (.ofNat 1), 68, 79, "夕方の決定も取り消す。"⟩]
  9 .throughEnd .unknown .unknown [] []

-- stage_a
#guard decisions "進行表の「間奏」は二か所ある。私は前半の間奏を延ばす案9を保留し、後半の間奏を延ばす案0は不採用と決めた。その後、前半についての保留を取り下げた。"
  [⟨0, 9, .judge .hold, 0, 33, "進行表の「間奏」は二か所ある。私は前半の間奏を延ばす案9を保留し、"⟩,
   ⟨1, 0, .judge .reject, 33, 53, "後半の間奏を延ばす案0は不採用と決めた。"⟩,
   ⟨2, 9, .withdraw (.ofNat 0), 53, 73, "その後、前半についての保留を取り下げた。"⟩]
  9 .throughEnd .unknown .unknown [1] []

-- stage_b
#guard decisions "進行表の「間奏」は二か所ある。私は前半の間奏を延ばす案9を保留し、後半の間奏を延ばす案0は不採用と決めた。その後、前半についての保留を取り下げた。"
  [⟨0, 9, .judge .hold, 0, 33, "進行表の「間奏」は二か所ある。私は前半の間奏を延ばす案9を保留し、"⟩,
   ⟨1, 0, .judge .reject, 33, 53, "後半の間奏を延ばす案0は不採用と決めた。"⟩,
   ⟨2, 9, .withdraw (.ofNat 0), 53, 73, "その後、前半についての保留を取り下げた。"⟩]
  0 .throughEnd .rejected .rejected [1] [1]

-- binding_a
#guard decisions "製本指示書で、私は布表紙にする案4を退けた。その不採用は取り消した。次に、しおり紐を付ける案8は保留にした。布表紙の案4は採用した。最後に取り下げたのは、しおり紐の保留だ。"
  [⟨0, 4, .judge .reject, 0, 22, "製本指示書で、私は布表紙にする案4を退けた。"⟩,
   ⟨1, 4, .withdraw (.ofNat 0), 22, 34, "その不採用は取り消した。"⟩,
   ⟨2, 8, .judge .hold, 34, 54, "次に、しおり紐を付ける案8は保留にした。"⟩,
   ⟨3, 4, .judge .accept, 54, 66, "布表紙の案4は採用した。"⟩,
   ⟨4, 8, .withdraw (.ofNat 2), 66, 86, "最後に取り下げたのは、しおり紐の保留だ。"⟩]
  8 .throughEnd .unknown .unknown [3] []

-- binding_b
#guard decisions "製本指示書で、私は布表紙にする案4を退けた。その不採用は取り消した。次に、しおり紐を付ける案8は保留にした。布表紙の案4は採用した。最後に取り下げたのは、布表紙の採用だ。"
  [⟨0, 4, .judge .reject, 0, 22, "製本指示書で、私は布表紙にする案4を退けた。"⟩,
   ⟨1, 4, .withdraw (.ofNat 0), 22, 34, "その不採用は取り消した。"⟩,
   ⟨2, 8, .judge .hold, 34, 54, "次に、しおり紐を付ける案8は保留にした。"⟩,
   ⟨3, 4, .judge .accept, 54, 66, "布表紙の案4は採用した。"⟩,
   ⟨4, 4, .withdraw (.ofNat 3), 66, 85, "最後に取り下げたのは、布表紙の採用だ。"⟩]
  8 .throughEnd .held .held [2] [2]

-- garden_a
#guard decisions "「配植図の案1、池の縁に菖蒲を植える案を私は採った。ところが同じ案1に不採用とも私が書いた。」（記録の末尾まで確認済み）"
  [⟨0, 1, .judge .accept, 0, 26, "「配植図の案1、池の縁に菖蒲を植える案を私は採った。"⟩,
   ⟨1, 1, .judge .reject, 26, 47, "ところが同じ案1に不採用とも私が書いた。」"⟩]
  1 .throughEnd .conflict .conflict [0, 1] [0, 1]

-- garden_b
#guard decisions "「配植図の案1、池の縁に菖蒲を植える案を私は採った。ところが同じ案1に不採用とも私が書いた。」（後半はまだ読んでいない）"
  [⟨0, 1, .judge .accept, 0, 26, "「配植図の案1、池の縁に菖蒲を植える案を私は採った。"⟩,
   ⟨1, 1, .judge .reject, 26, 47, "ところが同じ案1に不採用とも私が書いた。」"⟩]
  1 .partialHistory .unconfirmed .conflict [0, 1] [0, 1]

-- camera_a
#guard decisions "撮影台本では案4の長回しを私が提案した。長回しの可否については、いまは判断を保留する。その保留は変えない。"
  [⟨0, 4, .judge .hold, 20, 43, "長回しの可否については、いまは判断を保留する。"⟩]
  4 .throughEnd .held .held [0] [0]

-- camera_b
#guard decisions "撮影台本では案4の長回しを私が提案した。長回しの可否については、いまは判断を保留する。その保留は取り消す。"
  [⟨0, 4, .judge .hold, 20, 43, "長回しの可否については、いまは判断を保留する。"⟩,
   ⟨1, 4, .withdraw (.ofNat 0), 43, 53, "その保留は取り消す。"⟩]
  4 .throughEnd .unknown .unknown [] []
