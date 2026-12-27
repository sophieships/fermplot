export LEAN_PATH := .build
export LEAN_NUM_THREADS := 1
BACKEND ?= ../../backend
PYTHON ?= $(BACKEND)/.venv/bin/python
LEAN := lean -j1 -DwarningAsError=true

.PHONY: check proof replay
check: proof replay

proof: .build/Check.olean
	leanchecker -v $(filter-out Audit,$(basename $(wildcard *.lean)))
	$(LEAN) Audit.lean

replay: .build/Check.olean
	PYTHONPATH="$(abspath $(BACKEND))" $(PYTHON) -B replay_closure.py
	PYTHONPATH="$(abspath $(BACKEND))" $(PYTHON) -B replay_joint.py
	PYTHONPATH="$(abspath $(BACKEND))" $(PYTHON) -B replay_deletion.py

.build/Exact.olean: .build/Linear.olean
.build/Joint.olean: .build/Linear.olean
.build/Deletion.olean: .build/Linear.olean
.build/Reader.olean: .build/Linear.olean
.build/JointReplay.olean: .build/Joint.olean .build/Reader.olean
.build/DeletionReplay.olean: .build/Deletion.olean .build/Exact.olean .build/Reader.olean
.build/Closure.olean: .build/Reader.olean
.build/Check.olean: .build/Closure.olean .build/JointReplay.olean .build/DeletionReplay.olean

.build/%.olean: %.lean lean-toolchain
	@mkdir -p .build
	$(LEAN) -o $@ $<
