import Live

open Spike.Linear Spike.Linear.Live

-- Adjacent doubles around ±1 have different spacings on the two sides.
#guard nearest64 (1 - 1/2^54) 1
#guard !nearest64 (1 - 1/2^53) 1
#guard nearest64 (1 + 1/2^53) 1
#guard !nearest64 (1 + 1/2^53) (1 + 1/2^52)
#guard nearest64 (1 + 3/2^53) (1 + 2/2^52)
#guard nearest64 (-1 + 1/2^54) (-1)
#guard !nearest64 (-1 + 1/2^53) (-1)
#guard nearest64 (-1 - 1/2^53) (-1)
#guard nearest64 (1/2^1075) 0
#guard !nearest64 (1/2^1075) (1/2^1074)
#guard nearest64 (3/2^1075) (1/2^1073)
#guard nearest64 (2^1024 - 2^971) (2^1024 - 2^971)
#guard !nearest64 (2^1024 - 2^970) (2^1024 - 2^971)
#guard !nearest64 (2^1024) (2^1024)
#guard !nearest64 (1/3) (1/3)
#guard nearest64 (1/3) (6004799503160661/2^54)
#guard !nearest64 (1/3) (6004799503160662/2^54)
#guard !sameCell (2001/2000) 1 (1/1000)

-- The exact sum is halfway between two doubles. It rounds to 1 before division.
#guard reportedMean ((1 + 1/2^53)/3) 3 (6004799503160661/2^54)
#guard !reportedMean ((1 + 1/2^53)/3) 3 (6004799503160662/2^54)
#guard reportedMean ((-1 - 1/2^53)/3) 3 (-6004799503160661/2^54)
#guard !reportedMean 0 0 0

#guard sameCell (10 - 1/2^49) 10 (1/100)
#guard sameCell (10 + 1/2^49) 10 (1/100)
#guard sameCell (10 + 1/250) 10 (1/100)
#guard !sameCell (10 - 1/250) 10 (1/100)
#guard !sameCell (10 - 1/2000) 10 (1/100)
#guard !sameCell (10 + 1/200) 10 (1/100)
#guard !sameCell 10 10 (1/1000)
#guard sameCell 999999 1000000 1000

private def row (id : String) (g : Option String) (a value : Rat) : Run :=
  ⟨id,id,g,⟨a,0,0⟩,value⟩

#guard ((aggregate [row "b" (some "a") 0 2, row "a" none 0 10, row "c" (some "a") 0 6]).map
    (fun bs => bs.map fun b => (b.id, b.mean))) = some [("a", 10), ("b", 4)]
#guard (aggregate [row "a" (some "g") 0 2, row "b" (some "g") 1 6]).isNone
