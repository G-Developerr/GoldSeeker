/** Hands a question to the assistant's page without putting it in the address bar or the browser history. */
const KEY = "goldseeker:ask";
export const ASK_EVENT = "goldseeker:ask";

export function handOver(question: string): void {
  try {
    sessionStorage.setItem(KEY, question);
  } catch {
    /* private mode: the page opens without the question */
  }
  window.dispatchEvent(new Event(ASK_EVENT));
}

export function takeOver(): string | null {
  try {
    const q = sessionStorage.getItem(KEY);
    sessionStorage.removeItem(KEY);
    return q;
  } catch {
    return null;
  }
}
