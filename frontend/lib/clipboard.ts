/**
 * Copy text to the clipboard.
 *
 * The Clipboard API exists only in a secure context, and Forge's default
 * deploy is plain HTTP on the LAN, where `navigator.clipboard` is undefined.
 * There, copy through a hidden textarea and `document.execCommand("copy")`,
 * which still works from a click. Focus goes back where it was.
 */
export async function copyText(value: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return;
    } catch {
      // Permission denied or no focus: try the legacy path below.
    }
  }

  const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const area = document.createElement("textarea");
  area.value = value;
  area.setAttribute("readonly", "");
  area.setAttribute("aria-hidden", "true");
  area.style.position = "fixed";
  area.style.top = "0";
  area.style.left = "0";
  area.style.opacity = "0";
  area.style.pointerEvents = "none";
  document.body.appendChild(area);
  try {
    area.select();
    area.setSelectionRange(0, value.length);
    if (!document.execCommand("copy")) throw new Error("copy command was refused");
  } finally {
    area.remove();
    previous?.focus({ preventScroll: true });
  }
}
