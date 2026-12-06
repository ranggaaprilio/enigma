/** Plan 14 E6: the tour is shown once per person per browser (`localStorage`). */
const TOUR_KEY = "enigma.tour-seen";

const keyFor = (userId: string | null) => (userId ? `${TOUR_KEY}:${userId}` : TOUR_KEY);

/** Whether this person has seen (or skipped) the tour in this browser. */
export function tourSeen(userId: string | null): boolean {
  try {
    return window.localStorage.getItem(keyFor(userId)) === "1";
  } catch {
    // Private mode: never show it uninvited.
    return true;
  }
}

export function markTourSeen(userId: string | null): void {
  try {
    window.localStorage.setItem(keyFor(userId), "1");
  } catch {
    // Private mode: nothing to remember.
  }
}
