# Artifacts and boards

**Artifact**:
A chart, a response table, a response summary number (KPI), or text that a workspace keeps.

**Artifact version**:
The settings of an artifact at one time. Example: the runs and the metrics that a chart
shows. A change to the settings makes a new artifact version.

**Saved output**:
The output of an artifact version, with the exact revisions of any runs it used. A
refresh can reuse an existing output if the definition, inputs, presentation and payload
match. The API calls a saved output a `materialization`.

**Board**:
An arrangement of artifacts with captions. A grid board can show artifacts side by side
on a wide screen.
A document board shows them in sequence. Each item follows its artifact's current saved
output or shows the one the author pinned.

**Report edition**:
A fixed copy of a document board's saved outputs, order, captions and citations. A
scientist makes the copy by publishing the board as a report. A citation links a
statement to its supporting saved output. Members of the workspace can read the edition.
_Avoid_: report publication, snapshot
