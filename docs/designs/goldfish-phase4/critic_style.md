# Style review — phase4-board-rules-routing.md (lines 1-185)

Reviewer: egm-style (Technical Copy Editor). Mode: REVIEW. Read-only; no repo files touched.

Scope: lines 1-185 of docs/designs/phase4-board-rules-routing.md.
Rubric: plain English, no glazing/adjectives, no banned words, consistent tense and voice,
tight prose without filler, consistent heading and list formatting, no jargon without
definition, readable to someone outside the project.

Counts: 0 Blocker, 5 Major, 10 Nit. No banned words found in scope.

## Major

### M1. "D-drag" is never defined
- Severity: Major
- Lines: 19, 49, 113, 143
- Evidence: "D-drag keeps 45-degree postures"; "D-drag on a segment keeps 45-degree postures"; "**D-drag semantics.**"; "the existing width-preset and D-drag tests".
- Rationale: The document states what D-drag preserves but never what the gesture is. An outside reader cannot tell whether it is a key-modifier drag, a double-click, or a named tool. The term is the subject of goal 2 and item 3 of merge 1, so the omission hides a central requirement.
- Suggested fix: Define once at first use, e.g. "D-drag (dragging a segment while holding D) keeps 45-degree postures".

### M2. "ledger" / "ledger step" is never defined
- Severity: Major
- Lines: 50, 85, 117, 124, 138, 154
- Evidence: "One ledger step, byte-exact undo"; "pcb_model.py (ledger, byte-exact undo)"; "pass the acting session/agent into the ledger"; "recorded in the same ledger step"; "pcb_model ledger".
- Rationale: The ledger is the mechanism behind every undo guarantee in the document, but the term is only ever named, never explained. It is internal project vocabulary.
- Suggested fix: Define once, e.g. "the pcb_model ledger (the append-only edit log that makes undo byte-exact)".

### M3. "the L-item of the parity plan" and "parity-doc phase contract" are unexplained
- Severity: Major
- Lines: 160 (also 33, 60-61)
- Evidence: "Rejected: the L-item of the parity plan; shipping it inside an already-red diff risks never landing anything."; "both ending merge-ready per the parity-doc phase contract".
- Rationale: The L-item is the sole stated reason for rejecting the cascade-shove alternative. A reader who does not know the parity plan cannot follow the justification. "Parity doc" appears three times and is never identified by path or title.
- Suggested fix: Name the document once (path or title) and spell out L-item, e.g. "the L-item (largest work item) in the parity plan".

### M4. Internal review-process terms: "the brainstorm review" and "the review swarm"
- Severity: Major
- Lines: 26, 181-182
- Evidence: "Two root-cause bugs were found and fixed during the brainstorm review"; "Rejected by the review swarm: ...".
- Rationale: Both terms describe an internal workflow an outside reader cannot map to anything. The second one is also the attribution of a decision; without knowing what a review swarm is, the reader cannot tell who rejected it or on what authority.
- Suggested fix: "during the design review" and "rejected during the phase-4 review", or define the terms once.

### M5. Unverified usage-frequency claim, stated twice
- Severity: Major
- Lines: 15-16 and 178-179
- Evidence: "the two routing interactions used most often in daily design work" and "it breaks postures pcbnew keeps and is the most-used routing interaction".
- Rationale: A claim about usage frequency is not verifiable from the document. It appears twice as supporting justification, and the repetition adds nothing.
- Suggested fix: Cite a source (parity doc row, telemetry) or drop the frequency and say "a core routing interaction" in both places.

## Nit

### N1. Inconsistent blank lines between sections
- Lines: 2-4, 71-72, 156-157
- Evidence: Three blank lines after the title; two blank lines before "## 5. Technical Plan" and "## 6. Alternatives Considered"; one blank line everywhere else.
- Suggested fix: Use one blank line before every heading.

### N2. "walkaround around" repeats the same preposition
- Line: 40
- Evidence: "A* walkaround around copper and a single-level push-and-shove".
- Suggested fix: "A* walkaround for copper obstacles" or "A* routing around copper".

### N3. "untracked junk" is a subjective label
- Line: 125
- Evidence: "Gitignore the untracked junk (`.gjc/`, `.netloom-inbox/`, lock files)".
- Rationale: "Junk" is an editorial value judgment on files, not a description.
- Suggested fix: "untracked artifacts".

### N4. "already-red diff" is vague
- Line: 161
- Evidence: "shipping it inside an already-red diff risks never landing anything".
- Suggested fix: State the size already given at line 24, e.g. "a diff already spanning +458/-40 plus untracked files".

### N5. "# ponytail:" convention is unexplained
- Line: 135
- Evidence: "`# ponytail:` header already documents the single-level ceiling and the 40k-node board bound."
- Rationale: The sentence survives without knowing the convention, but the term is internal and undefined.
- Suggested fix: "the file's header comment already documents ...", or add one clause saying what the ponytail convention marks.

### N6. Numbered list continues across subsection headings
- Lines: 98-143
- Evidence: Items 1-5 sit under "### What changes (merge 1)"; items 6-8 continue the same numbering under "### What changes (merge 2)".
- Suggested fix: Restart at 1 under merge 2, or prefix items with their merge ("Merge 1 — 1.").

### N7. "postures" is KiCad vocabulary, never defined
- Lines: 15, 19, 39, 49, 134, 175
- Evidence: "breaking 45-degree postures pcbnew keeps"; "pcbnew users expect 45-degree postures".
- Suggested fix: Define once at first use: "postures (pcbnew's 45-degree diagonal segment orientations)".

### N8. Overloaded sentence with verbless fragments
- Lines: 33-35
- Evidence: "Two merges, both ending merge-ready per the parity-doc phase contract (commands in `view_commands.py`, validated, undoable, agent-attributed; oracle tests against kicad-cli where one exists; Playwright coverage):".
- Rationale: The contract terms are packed into one parenthetical; "oracle tests against kicad-cli where one exists" and "Playwright coverage" lack verbs.
- Suggested fix: Break the contract into a short sub-list under the sentence.

### N9. Missing hyphen in "general purpose"
- Line: 69
- Evidence: "A general purpose rules engine".
- Suggested fix: "A general-purpose rules engine".

### N10. "cheap" is an unquantified performance claim
- Line: 176
- Evidence: "Collinear merge is cheap relative to the A* itself."
- Suggested fix: Give the complexity ("the merge is O(n) in the path length") or drop the word.
