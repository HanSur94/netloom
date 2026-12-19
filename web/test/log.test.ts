import { describe, expect, it } from "vitest";
import { LogPanel, undoRows, type LogEntry } from "../src/app/log";

const e = (file: string, undoable = true): LogEntry => ({ time: "", text: "x", bad: false, file, undoable });

describe("undoRows", () => {
  it("keeps Undo on the newest edit of each file only", () => {
    const a1 = e("a");
    const a2 = e("a");
    const b = e("b");
    const rows = undoRows([a1, b, a2]);
    expect(rows.size).toBe(2);
    expect(rows.has(a2) && rows.has(b) && !rows.has(a1)).toBe(true);
  });
  it("an entry invalidated by a later change of the file has no Undo", () => {
    const a = e("a", false); // what LogPanel.invalidate does when any change lands on the file
    expect(undoRows([a]).size).toBe(0);
  });
});

describe("LogPanel", () => {
  const panel = () => {
    const el = { addEventListener: () => undefined, scrollHeight: 0, scrollTop: 0, clientHeight: 0, innerHTML: "" } as unknown as HTMLElement;
    const bp = { onShow: () => undefined, setCount: () => undefined, isOpen: false, tab: "log" } as never;
    return new LogPanel(el, bp);
  };
  it("invalidate takes Undo from the earlier lines of that file only", () => {
    const p = panel();
    p.add("agent: moved R1", false, { file: "a", undoable: true });
    p.add("agent: moved Q1", false, { file: "b", undoable: true });
    p.invalidate("a");
    expect(undoRows(p.entries).size).toBe(1);
    expect(undoRows(p.entries).has(p.entries[1])).toBe(true);
  });
  it("an outside change after an edit ends that edit's Undo", () => {
    const p = panel();
    p.add("agent: moved R1", false, { file: "a", undoable: true });
    p.add("external: moved C3", false, { file: "a", undoable: false });
    expect(undoRows(p.entries).size).toBe(0);
  });
  it("is never on a notice or an error", () => {
    const p = panel();
    p.add("saved");
    p.add("failed", true);
    expect(undoRows(p.entries).size).toBe(0);
  });
  it("a logged undo clears the row of the edit it took back", () => {
    const p = panel();
    p.add("agent: moved R1", false, { file: "a", undoable: true });
    p.add("agent: undo moved R1", false, { file: "a", undoable: false });
    expect(undoRows(p.entries).size).toBe(0);
  });
});
