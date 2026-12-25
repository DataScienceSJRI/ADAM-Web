// Values the server writes into DietRecall."notes" for its own bookkeeping. Anything
// else is something the participant or a staff member typed.
const SYSTEM_NOTES = new Set(["changed", "pending_review", "reading", "verified", "skipped"]);

export const typedNote = (note: string | null | undefined): string | null =>
  note && !SYSTEM_NOTES.has(note) ? note : null;
