"""Harness-neutral handoff when an agent run has to stop at a limit.

The run asks one short follow-up turn for handoff notes, the notes go to the
end of the plan's notes (replacing the section of an earlier pause) and the
run ends as "paused", not failed. The harness passes in what is its own: the
name, the tool-call limit and the function that runs the handoff turn. This
module imports no harness."""

HANDOFF_TRAIL = 40                     # transcript lines the hand-off turn is shown
HANDOFF_HEADING = "## Handoff (paused"      # ... at the usage limit) / after N tool calls)


def budget_passed(tokens, cost, token_budget=0, cost_budget=0):
    """True when the run's tokens or USD cost reached a non-zero budget. 0 (or
    nothing) is no limit for that dimension; a missing or zero cost never
    triggers the cost budget."""
    def num(v):
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
    if num(token_budget) > 0 and num(tokens) >= token_budget:
        return True
    return num(cost_budget) > 0 and num(cost) > 0 and cost >= cost_budget


def handoff_prompt(text, trail, max_calls, capped=False, product="Claude Code"):
    return (("This run reached its limit of %d tool calls" % max_calls if capped
             else "The %s usage limit is nearly reached" % product) + ", so this work stops "
            "here and a later run will continue it. Write handoff notes for that "
            "run: what the user asked, what is done, what is half done or "
            "staged, what comes next and any decision it must not undo. Answer "
            "with the notes only, as short plain Markdown. Do not call any tool.\n\n"
            "The user's request:\n%s\n\nWhat the run did so far:\n%s"
            % (text, "\n".join(trail[-HANDOFF_TRAIL:]) or "(nothing yet)"))


def store_handoff(project_dir, notes, max_calls, capped=False):
    """Put the handoff notes at the end of the plan's notes, through plan.update.
    A section from an earlier pause is replaced. True when it was stored."""
    import agent_core
    import agent_plan
    old = agent_plan.load_notes(project_dir)
    for known in (HANDOFF_HEADING + " at the usage limit)", HANDOFF_HEADING + " after "):
        old = old.split(known)[0]
    old = old.rstrip()
    heading = HANDOFF_HEADING + (" after %d tool calls)" % max_calls if capped
                                 else " at the usage limit)")
    body = "%s%s\n\n%s\n" % (old + "\n\n" if old else "", heading, notes)
    try:
        result = agent_core.execute_tool(project_dir, "plan.update", {"notes": body})
    except ValueError:
        return False                       # e.g. the notes would pass 64 KiB
    return bool(isinstance(result, dict) and result.get("ok"))


def pause(project_dir, text, trail, calls, emit, harness, max_calls, run_turn,
          capped=False, product="Claude Code"):
    """The wrap-up: one handoff turn (run_turn(prompt) -> notes or ""), its notes
    into the plan, a paused result."""
    notes = run_turn(handoff_prompt(text, trail, max_calls, capped, product))
    stored = bool(notes) and store_handoff(project_dir, notes, max_calls, capped)
    emit("paused %s — handoff notes %s the plan (notes.md)"
         % ("after %d tool calls" % max_calls if capped else "at the usage limit",
            "saved to" if stored else "could not be saved to"))
    return {"ok": True, "status": "paused_limit", "harness": harness,
            "paused": "calls" if capped else "limit",
            "tool_calls": calls, "handoff": notes if stored else ""}
