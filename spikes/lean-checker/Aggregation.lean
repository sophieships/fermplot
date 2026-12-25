import Live

open Std Lean.Grind
namespace Spike.Linear.Live

/-- The key `aggregate` groups by. A grouped and an independent run never share one, even when
the group label equals the unit. -/
def Run.batch (r : Run) : Bool × String := (r.group.isSome, r.group.getD r.unit)

private def build : List Run → Option Batch
  | [] => none
  | first :: rest => do
    guard (rest.all fun r => r.levels == first.levels)
    return ⟨rest.foldl (fun i r => min i r.unit) first.unit,
      (first :: rest).map fun r => (r.id,r.value), first.levels,
      rest.foldl (fun v r => v + r.value) first.value / (first :: rest).length⟩

private def collect (rows : List Run) (k : Bool × String) : List Run :=
  (rows.filter (fun r => r.batch == k)).mergeSort (fun a b => a.id ≤ b.id)

private theorem aggregate_eq (rows : List Run) : aggregate rows = (do
    let groups ← (rows.map Run.batch).eraseDups.mapM fun k => build (collect rows k)
    return groups.mergeSort fun a b => a.id ≤ b.id) := by
  have (k : Bool × String) : build (collect rows k) = (do
      let first :: rest := collect rows k | none
      guard (rest.all fun r => r.levels == first.levels)
      return Batch.mk (rest.foldl (fun i r => min i r.unit) first.unit)
        ((collect rows k).map fun r => (r.id,r.value)) first.levels
        (rest.foldl (fun v r => v + r.value) first.value / (collect rows k).length)) := by
    cases collect rows k <;> rfl
  simp only [this]
  rfl

/-- `b` is the exact summary of the runs `g`. -/
structure Represents (b : Batch) (g : List Run) : Prop where
  nonempty : g ≠ []
  members : b.members = g.map fun r => (r.id,r.value)
  ordered : g.Pairwise fun r s => r.id ≤ s.id
  common : ∀ r ∈ g, ∀ s ∈ g, r.batch = s.batch
  levels : ∀ r ∈ g, r.levels = b.levels
  id_mem : b.id ∈ g.map Run.unit
  id_le : ∀ r ∈ g, b.id ≤ r.unit
  mean : b.mean = (g.map Run.value).sum / g.length

private theorem least (l : List Run) (a : String) :
    l.foldl (fun i r => min i r.unit) a ∈ a :: l.map Run.unit ∧
    l.foldl (fun i r => min i r.unit) a ≤ a ∧
    ∀ r ∈ l, l.foldl (fun i r => min i r.unit) a ≤ r.unit := by
  induction l generalizing a with
  | nil => simp
  | cons x l ih =>
    obtain ⟨mem,le,all⟩ := ih (min a x.unit)
    simp only [List.foldl_cons, List.map_cons, List.mem_cons] at mem ⊢
    refine ⟨?_, Std.le_trans le Std.min_le_left, ?_⟩
    · rcases mem with h | h
      · rw [h]
        rcases Std.min_eq_or (a := a) (b := x.unit) with h | h <;> simp [h]
      · exact .inr (.inr h)
    · rintro r (rfl | h)
      · exact Std.le_trans le Std.min_le_right
      · exact all r h

private theorem total (l : List Run) (a : Rat) :
    l.foldl (fun v r => v + r.value) a = a + (l.map Run.value).sum := by
  induction l generalizing a with
  | nil => simp [Rat.add_zero]
  | cons x l ih => simp [ih, Rat.add_assoc]

private theorem build_sound {g : List Run} {b : Batch} (h : build g = some b)
    (ordered : g.Pairwise fun r s => r.id ≤ s.id)
    (common : ∀ r ∈ g, ∀ s ∈ g, r.batch = s.batch) : Represents b g := by
  cases g with
  | nil => contradiction
  | cons first rest =>
    simp only [build, guard, Option.bind_eq_bind] at h
    split at h
    · rename_i same
      cases h
      obtain ⟨mem,le,all⟩ := least rest first.unit
      refine ⟨by simp, rfl, ordered, common, ?_, mem, ?_, ?_⟩
      · simpa using same
      · simpa using ⟨le,all⟩
      · simp [total]
    · contradiction

private theorem mapM_pairs {f : α → Option β} {l : List α} {out : List β} (h : l.mapM f = some out) :
    ∃ ps : List (β × α), ps.map Prod.fst = out ∧ ps.map Prod.snd = l ∧ ∀ p ∈ ps, f p.2 = some p.1 := by
  induction l generalizing out with
  | nil => simp at h; exact ⟨[], by simp [h]⟩
  | cons a l ih =>
    simp [List.mapM_cons, Option.bind_eq_some_iff] at h
    obtain ⟨b,hb,bs,hbs,rfl⟩ := h
    obtain ⟨ps,rfl,rfl,ok⟩ := ih hbs
    exact ⟨(b,a) :: ps, by simp, by simp, by simpa using ⟨hb, fun x y => ok (x,y)⟩⟩

private theorem eraseDups_nodup [BEq α] [LawfulBEq α] (l : List α) : l.eraseDups.Nodup := by
  match l with
  | [] => simp
  | a :: l =>
    rw [List.eraseDups_cons, List.nodup_cons]
    exact ⟨by simp [List.mem_eraseDups], eraseDups_nodup _⟩
termination_by l.length
decreasing_by simpa using Nat.lt_succ_of_le (List.length_filter_le _ _)

private theorem partition_perm [BEq κ] [LawfulBEq κ] (f : α → κ) (l : List α) {ks : List κ}
    (nodup : ks.Nodup) :
    (ks.flatMap fun k => l.filter (f · == k)).Perm (l.filter (ks.contains <| f ·)) := by
  induction ks with
  | nil => simp
  | cons k ks ih =>
    rw [List.nodup_cons] at nodup
    have split := List.filter_append_perm (f · == k) (l.filter ((k :: ks).contains <| f ·))
    rw [List.filter_filter, List.filter_filter] at split
    rw [List.flatMap_cons]
    refine ((ih nodup.2).append_left _).trans (.trans (.of_eq ?_) split)
    congr 1 <;> apply List.filter_congr <;> intro x _
    · by_cases h : f x = k <;> simp [h]
    · by_cases h : f x = k <;> simp [h, nodup.1]

private theorem flatMap_perm {f g : α → List β} (l : List α) (h : ∀ a, (f a).Perm (g a)) :
    (l.flatMap f).Perm (l.flatMap g) := by
  induction l with
  | nil => simp
  | cons a l ih => simpa using (h a).append ih

private theorem partition (rows : List Run) :
    ((rows.map Run.batch).eraseDups.flatMap (collect rows)).Perm rows := by
  refine .trans ?_ ((partition_perm Run.batch rows (eraseDups_nodup (rows.map Run.batch))).trans
    (.of_eq ?_))
  · exact flatMap_perm _ fun k => List.mergeSort_perm _ _
  · rw [List.filter_eq_self]
    intro r hr
    simpa [List.mem_eraseDups] using ⟨r,hr,rfl⟩

private theorem collect_batch {rows : List Run} {k : Bool × String} {r : Run}
    (h : r ∈ collect rows k) : r.batch = k := by
  simpa using (List.mem_filter.mp ((List.mergeSort_perm _ _).mem_iff.mp h)).2

private theorem collect_ordered (rows : List Run) (k : Bool × String) :
    (collect rows k).Pairwise fun r s => r.id ≤ s.id := by
  have := List.pairwise_mergeSort (le := fun a b : Run => decide (a.id ≤ b.id))
    (fun _ _ _ h t => by simp at *; exact Std.le_trans h t)
    (fun _ _ => by simpa using Std.le_total) (rows.filter (fun r => r.batch == k))
  exact this.imp (by simp)

/-- The batches partition the runs: every run is in exactly one group, runs share a group exactly
when they share a key, and each batch summarizes its own group. -/
def Aggregates (batches : List Batch) (rows : List Run) : Prop :=
  ∃ groups : List (Batch × List Run),
    groups.map Prod.fst = batches ∧ (groups.flatMap Prod.snd).Perm rows ∧
    (∀ p ∈ groups, Represents p.1 p.2) ∧
    groups.Pairwise (fun p q => ∀ r ∈ p.2, ∀ s ∈ q.2, r.batch ≠ s.batch) ∧
    batches.Pairwise (fun a b => a.id ≤ b.id)

theorem aggregate_sound {rows : List Run} {batches : List Batch}
    (h : aggregate rows = some batches) : Aggregates batches rows := by
  simp [aggregate_eq, Option.bind_eq_some_iff] at h
  obtain ⟨out,hout,rfl⟩ := h
  obtain ⟨ps,rfl,keys,ok⟩ := mapM_pairs hout
  let pairs := ps.map fun p => (p.1, collect rows p.2)
  have sorted := List.mergeSort_perm pairs fun p q => p.1.id ≤ q.1.id
  refine ⟨pairs.mergeSort fun p q => p.1.id ≤ q.1.id, ?_, ?_, ?_, ?_, ?_⟩
  · rw [List.map_mergeSort (s := fun a b : Batch => decide (a.id ≤ b.id)) (fun _ _ _ _ => rfl)]
    simp [pairs, Function.comp_def]
  · refine (sorted.flatMap_right _).trans (.trans (.of_eq ?_) (partition rows))
    simp [pairs, ← keys, List.flatMap_map]
  · intro p hp
    obtain ⟨q,hq,rfl⟩ := List.mem_map.mp (sorted.mem_iff.mp hp)
    exact build_sound (ok q hq) (collect_ordered _ _)
      fun r hr s hs => (collect_batch hr).trans (collect_batch hs).symm
  · refine (sorted.pairwise_iff fun h r hr s hs e => h s hs r hr e.symm).mpr ?_
    have distinct := eraseDups_nodup (rows.map Run.batch)
    rw [← keys, List.Nodup, List.pairwise_map] at distinct
    refine List.pairwise_map.mpr (distinct.imp fun ne r hr s hs e => ne ?_)
    rw [← collect_batch hr, e, collect_batch hs]
  · have := List.pairwise_mergeSort (le := fun a b : Batch => decide (a.id ≤ b.id))
      (fun _ _ _ h t => by simp at *; exact Std.le_trans h t)
      (fun _ _ => by simpa using Std.le_total) (ps.map Prod.fst)
    exact this.imp (by simp)

/-- The member lists together hold each run's id and value exactly once. -/
theorem Aggregates.members {batches : List Batch} {rows : List Run} (h : Aggregates batches rows) :
    (batches.flatMap Batch.members).Perm (rows.map fun r => (r.id,r.value)) := by
  obtain ⟨groups,rfl,perm,sound,-,-⟩ := h
  refine .trans (.of_eq ?_) (perm.map _)
  clear perm
  induction groups with
  | nil => rfl
  | cons p groups ih =>
    simp only [List.map_cons, List.flatMap_cons, List.map_append]
    rw [(sound p List.mem_cons_self).members, ih fun q hq => sound q (List.mem_cons_of_mem _ hq)]

private theorem mapM_isSome {f : α → Option β} {l : List α} :
    (l.mapM f).isSome ↔ ∀ a ∈ l, (f a).isSome := by
  induction l with
  | nil => simp
  | cons a l ih =>
    rw [List.forall_mem_cons, ← ih]
    cases ha : f a <;> cases hl : l.mapM f <;> simp [List.mapM_cons, ha, hl]

private theorem build_isSome {g : List Run} :
    (build g).isSome ↔ g ≠ [] ∧ ∀ r ∈ g, ∀ s ∈ g, r.levels = s.levels := by
  cases g with
  | nil => simp [build]
  | cons first rest =>
    simp only [build, guard]
    split
    · rename_i same
      have same : ∀ r ∈ first :: rest, r.levels = first.levels := by simpa using same
      simpa using fun r hr s hs => (same r hr).trans (same s hs).symm
    · rename_i differ
      refine ⟨nofun, fun h => absurd ?_ differ⟩
      simpa using fun r hr => h.2 r (List.mem_cons_of_mem _ hr) first List.mem_cons_self

/-- `aggregate` refuses exactly the runs that share a key at different levels. -/
theorem aggregate_isSome {rows : List Run} :
    (aggregate rows).isSome ↔ ∀ r ∈ rows, ∀ s ∈ rows, r.batch = s.batch → r.levels = s.levels := by
  have mem {k r} : r ∈ collect rows k ↔ r ∈ rows ∧ r.batch = k := by
    rw [collect, (List.mergeSort_perm _ _).mem_iff]
    simp
  have : (aggregate rows).isSome ↔
      ((rows.map Run.batch).eraseDups.mapM fun k => build (collect rows k)).isSome := by
    rw [aggregate_eq]
    cases (rows.map Run.batch).eraseDups.mapM fun k => build (collect rows k) <;> simp
  rw [this, mapM_isSome]
  constructor
  · intro h r hr s hs e
    have := h r.batch (by simpa [List.mem_eraseDups] using ⟨r,hr,rfl⟩)
    exact (build_isSome.mp this).2 r (mem.mpr ⟨hr,rfl⟩) s (mem.mpr ⟨hs,e.symm⟩)
  · intro h k hk
    obtain ⟨r,hr,rfl⟩ := by simpa [List.mem_eraseDups] using hk
    refine build_isSome.mpr ⟨List.ne_nil_of_mem (mem.mpr ⟨hr,rfl⟩), fun a ha b hb => ?_⟩
    exact h a (mem.mp ha).1 b (mem.mp hb).1 ((mem.mp ha).2.trans (mem.mp hb).2.symm)

def Run.single (r : Run) : Batch := ⟨r.unit, [(r.id,r.value)], r.levels, r.value⟩

private theorem Represents.eq_single {b : Batch} {r : Run} (h : Represents b [r]) :
    b = r.single := by
  obtain ⟨_,members,_,_,levels,id,_,mean⟩ := h
  cases b
  simp at members levels id mean
  simp only [Run.single, Batch.mk.injEq]
  exact ⟨id, members, levels.symm, by grind⟩

/-- Independent runs on distinct units are not merged, reordered within a batch or dropped. -/
theorem Aggregates.independent {batches : List Batch} {rows : List Run}
    (h : Aggregates batches rows) (units : (rows.map Run.unit).Nodup)
    (single : ∀ r ∈ rows, r.group = none) : batches.Perm (rows.map Run.single) := by
  obtain ⟨groups,rfl,perm,sound,-,-⟩ := h
  refine .trans (.of_eq ?_) (perm.map Run.single)
  have distinct := (perm.map Run.unit).nodup_iff.mpr units
  replace single : ∀ r ∈ groups.flatMap Prod.snd, r.group = none :=
    fun r hr => single r (perm.mem_iff.mp hr)
  clear perm units
  induction groups with
  | nil => rfl
  | cons p groups ih =>
    obtain ⟨b,g⟩ := p
    simp only [List.flatMap_cons, List.map_append, List.nodup_append] at distinct
    simp only [List.flatMap_cons, List.mem_append] at single
    have rep : Represents b g := sound _ (.head _)
    have : ∃ r, g = [r] := by
      match g, rep with
      | [], rep => exact absurd rfl rep.nonempty
      | [r], _ => exact ⟨r,rfl⟩
      | r :: s :: g, rep =>
        have key := rep.common r (by simp) s (by simp)
        simp [Run.batch, single r (.inl (by simp)), single s (.inl (by simp))] at key
        simp [key] at distinct
    obtain ⟨r,rfl⟩ := this
    rw [List.map_cons, List.flatMap_cons, List.map_append,
      ih (fun p hp => sound p (.tail _ hp)) distinct.2.1 fun r hr => single r (.inr hr)]
    simp [rep.eq_single]

private def Post (read : Read α) (P : α → Prop) : Prop :=
  ∀ ts out, read ts = some out → P out.1

private theorem Post.pure {P : α → Prop} {a : α} (h : P a) : Post (pure a : Read α) P := by
  intro ts out eq
  cases eq
  exact h

private theorem Post.seq {f : Read α} {g : α → Read β} {Q : α → Prop} {P : β → Prop}
    (first : Post f Q) (next : ∀ a, Q a → Post (g a) P) : Post (f >>= g) P := by
  intro ts out eq
  obtain ⟨⟨a,rest⟩,ha,hg⟩ := Option.bind_eq_some_iff.mp (show (f ts).bind (fun x => g x.1 x.2) = _ from eq)
  exact next a (first ts _ ha) rest out hg

private theorem Post.skip {f : Read α} {g : α → Read β} {P : β → Prop}
    (next : ∀ a, Post (g a) P) : Post (f >>= g) P :=
  .seq (Q := fun _ => True) (fun _ _ _ => trivial) fun a _ => next a

private theorem Post.guard {p : Prop} [Decidable p] {g : Unit → Read β} {P : β → Prop}
    (next : p → Post (g ()) P) : Post (guard p >>= g) P := by
  refine .seq (Q := fun _ => p) ?_ fun _ => next
  intro ts out eq
  by_cases h : p
  · exact h
  · simp only [_root_.guard, h] at eq
    cases eq

private theorem Post.mapM {f : β → Read α} {P : α → Prop} (h : ∀ b, Post (f b) P) (l : List β) :
    Post (l.mapM f) fun out => ∀ a ∈ out, P a := by
  induction l with
  | nil => exact .pure (by simp)
  | cons b l ih =>
    rw [List.mapM_cons]
    exact .seq (h b) fun a ha => .seq ih fun as has => .pure (by simpa using ⟨ha,has⟩)

private theorem filterMap_ids (all : List (String × Option Run))
    (named : ∀ x ∈ all, ∀ r, x.2 = some r → r.id = x.1) :
    ((all.filterMap Prod.snd).map Run.id).Sublist (all.map Prod.fst) := by
  induction all with
  | nil => simp
  | cons x all ih =>
    have rest := ih fun y hy => named y (List.mem_cons_of_mem _ hy)
    obtain ⟨id,run⟩ := x
    cases run with
    | none => simpa using rest.cons id
    | some r => simpa [named (id,some r) List.mem_cons_self r rfl] using rest

/-- `source` accepts no two runs with one id or on one unit. -/
theorem source_nodup {ts : List String} {s : Source} (h : parse source ts = some s) :
    (s.rows.map Run.id).Nodup ∧ (s.rows.map Run.unit).Nodup := by
  suffices Post source fun s => (s.rows.map Run.id).Nodup ∧ (s.rows.map Run.unit).Nodup by
    simp only [parse, Option.bind_eq_bind, Option.bind_eq_some_iff] at h
    obtain ⟨⟨a,rest⟩,ha,eq⟩ := h
    cases rest <;> cases eq
    exact this _ _ ha
  unfold source
  repeat first | refine .guard fun _ => ?_ | refine .skip fun _ => ?_
  extract_lets finish
  have tail (side) : Post (finish side) fun s =>
      (s.rows.map Run.id).Nodup ∧ (s.rows.map Run.unit).Nodup := by
    refine .skip fun _ => .skip fun _ => .skip fun _ => .skip fun _ => .guard fun _ => .skip fun _ =>
      .seq (.mapM (P := fun x => ∀ r, x.2 = some r → r.id = x.1) (fun _ => ?_) _) fun all named =>
      .guard fun ids => .guard fun units => .pure ⟨(filterMap_ids all named).nodup ids, units⟩
    refine .skip fun id => .skip fun _ => ?_
    repeat first
      | exact .pure (by simp)
      | refine .guard fun _ => ?_
      | refine .skip fun _ => ?_
      | split
  split <;> exact .skip fun _ => tail _

def encode (coding : Box) (x : Point Rat) : Point Rat :=
  ⟨(x.a - coding.a.lo) / coding.a.hi, (x.b - coding.b.lo) / coding.b.hi,
   (x.c - coding.c.lo) / coding.c.hi⟩

/-- The fitted study has one row for each batch: its coded levels and its mean. -/
theorem derive_sound {s : Source} {d : Derived} (h : derive s = some d) :
    Aggregates (List.ofFn d.batches) s.rows ∧
    ∀ i, d.study.points i = encode d.coding (d.batches i).levels ∧
      d.study.y i = (d.batches i).mean := by
  simp [derive, Option.bind_eq_some_iff] at h
  obtain ⟨rows,hrows,t,_,a,_,b,_,c,_,rfl⟩ := h
  refine ⟨?_, fun i => ⟨rfl,rfl⟩⟩
  have : List.ofFn rows.get = rows := List.ofFn_getElem
  rw [this]
  exact aggregate_sound hrows

/-- Every claim is about a study whose rows summarize exactly the input runs, each with its own id
and unit. Unless the claim is `grouped`, each study row is one run. -/
theorem claim_rows {raw observed cert : String} {r : Replay} {k : Claim}
    (h : decode raw observed cert = some r) (ok : r.claim r.result = some k) :
    (r.input.rows.map Run.id).Nodup ∧ (r.input.rows.map Run.unit).Nodup ∧
    Aggregates (List.ofFn r.data.batches) r.input.rows ∧
    (∀ i, r.data.study.points i = encode r.data.coding (r.data.batches i).levels ∧
      r.data.study.y i = (r.data.batches i).mean) ∧
    (k ≠ .grouped → (List.ofFn r.data.batches).Perm (r.input.rows.map Run.single)) := by
  simp [decode, Option.bind_eq_some_iff] at h
  obtain ⟨_,s,hs,d,hd,o,_,c,_,rfl⟩ := h
  obtain ⟨agg,rows⟩ := derive_sound hd
  obtain ⟨ids,units⟩ := source_nodup hs
  refine ⟨ids, units, agg, rows, fun ne => agg.independent units ?_⟩
  simp only [Replay.claim] at ok
  split at ok
  · have := policy_sound _ _ _ ok
    cases k with
    | verified => exact this.2
    | grouped => contradiction
    | fallback => exact this.2.2.2
  · contradiction

end Spike.Linear.Live
