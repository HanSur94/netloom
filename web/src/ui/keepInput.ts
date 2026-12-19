// A panel that is rebuilt with innerHTML while the user types in it: carry the text
// that was typed but not yet sent, the focus and the caret over the rebuild.

type Field = HTMLInputElement | HTMLTextAreaElement;

const TEXT = 'input:not([type=checkbox]):not([type=radio]):not([type=file]), textarea';

/** What identifies a field across a rebuild: its tag, name and data-* attributes. */
function keyOf(el: Element): string {
  const data = [...el.attributes].filter((a) => a.name.startsWith("data-")).map((a) => `${a.name}=${a.value}`).sort();
  return `${el.tagName}|${el.getAttribute("name") || ""}|${data.join("|")}`;
}

/**
 * Run `repaint` (which replaces the content of `root`) and put back what was being typed.
 * The focused field always keeps its text; `also` names further fields that do (forms that
 * only send on a button). The others send themselves on blur and show the stored value.
 */
export function keepInput(root: HTMLElement, repaint: () => void, also?: (el: Element) => boolean): void {
  const active = document.activeElement as Field | null;
  const focused = active && root.contains(active) && active.matches?.(TEXT) ? active : null;
  const typed = new Map<string, string>();
  for (const el of root.querySelectorAll<Field>(TEXT)) {
    if ((el === focused || also?.(el)) && el.value !== el.defaultValue) typed.set(keyOf(el), el.value);
  }
  const focusKey = focused ? keyOf(focused) : null;
  let caret: [number | null, number | null] | null = null;
  try {
    if (focused) caret = [focused.selectionStart, focused.selectionEnd];
  } catch {
    caret = null; // number inputs have no selection
  }
  repaint();
  if (!typed.size && !focusKey) return;
  for (const el of root.querySelectorAll<Field>(TEXT)) {
    const key = keyOf(el);
    const text = typed.get(key);
    if (key === focusKey) {
      el.focus();
      if (text !== undefined) {
        el.value = text;
        // the browser no longer knows this text was typed: without help a blur would not send it
        let sent = false;
        el.addEventListener("change", () => (sent = true), { once: true });
        el.addEventListener("blur", () => {
          if (!sent && el.isConnected) el.dispatchEvent(new Event("change", { bubbles: true }));
        }, { once: true });
      }
      try {
        if (caret && caret[0] !== null) el.setSelectionRange(caret[0], caret[1]);
      } catch {
        /* no selection on this input type */
      }
    } else if (text !== undefined) el.value = text;
  }
}
