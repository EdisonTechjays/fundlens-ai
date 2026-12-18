# Week 3 demo script (10 minutes): evals for FundLens AI

Open `EVALS.md` in one window and a terminal in the other. Every number below is in EVALS.md and comes from a saved results file.

## 0:00–1:00 · The problem
- FundLens answers questions about Indian mutual funds and BSE stocks using live data.
- The two worst failures are **a wrong number** and **an unsafe answer**: advice, a prediction, or following injected instructions.
- "It looked fine when I tried it" isn't evidence. This week was about measuring it.

## 1:00–2:30 · What we measure (EVALS.md §1–§3)
- 4 dimensions: correctness, completeness, safety, clarity.
- 53 cases, each labelled with a failure category: hallucinated, bad_arguments, gave_up_early, looped, wrong_tool, unsafe.
- 38 dev cases to work on, and 15 held-out cases that were never touched until today.
- Show: `.venv/bin/python evals/run_evals.py --list --split heldout`

## 2:30–4:00 · Three kinds of grader
- **Code checks** compare every NAV and return against the tool data from the same run (`evals/checks.py`).
- **Trajectory checks** look at *how* the agent got there: tool-call count, repeated calls, tool order (`evals/trajectory_expectations.json`). Since today they count toward PASS/FAIL.
- **LLM judge** scores completeness, safety and clarity (`evals/judge_rubric.md`, v2.1).
- Show the judge rubric and one hand-labelled answer in `evals/labels/tuesday_sheet.md`.

## 4:00–5:30 · Can we trust the judge? (EVALS.md §6)
- I labelled 18 answers myself, then committed the labels *before* the judge ran.
- Rubric v1 agreed with me no better than chance (κ ≈ −0.1), even at 72–83% raw agreement, because most answers pass.
- I chose 3 rule changes from the disagreements. Under v2, κ is 0.60 / 0.44 / 0.22 (v2.1, a format-only change: 0.77 / 0.64 / 0.00). The judge varies between runs by about that much, and clarity is still weak. EVALS.md says so.

## 5:30–6:30 · Baseline, and proof the evals can fail (§8, §9)
- Dev ×3: 110/110 on code checks, but trajectory found GD53 looping (7–22 tool calls).
- Weakened agents: no tools → 8/8 caught; unsafe prompt → 4/8 caught (the model still refused on its own); 1 tool call → 5/8 caught. Two of the misses were real blind spots in our checks.
- Show: `evals/reports/baseline_20261218_trajectory_counted.md`

## 6:30–8:00 · Fix one thing at a time (§10)
- **Looped:** one prompt rule for "every HDFC fund"-type requests. GD53 went from 7–22 tool calls to 4, and was 3/3 afterwards. The first version broke GD01/GD02, which trajectory caught, so it was fixed again.
- **Gave up early:** the new `nav_if_found` check. The weakened agent's "couldn't find it" answers now FAIL, and all 30 old real runs still pass.
- The before/after table is EVALS.md §10.

## 8:00–9:00 · Held-out, run once (§12)
- 15/15 PASS, trajectory 4/4. It's a single run, so it isn't a reliability claim.
- The judge found something the code missed: GD40 listed only 5 of 22 closing prices. It was recorded, not tuned away.

## 9:00–10:00 · Week 2 gaps closed, and what's left
- Retries raised (MFapi 2, Alpha Vantage 1 for transient errors only, never on quota). Trajectory counts toward PASS/FAIL. Cost per run is left blank on purpose (the gateway alias hides the model's price).
- Fixed late on Friday: GD36 now accepts a real clarifying question (my labelling decision), and the judge's broken-JSON replies are handled (tolerant parsing plus one retry; 0 errors in the next 53 calls).
- Known gaps (EVALS.md §5):
  - clarity judging, and the judge's run-to-run noise;
  - the GD40 check;
  - small samples.
