"use client";

// Where a participant stands in the study, as set by staff.

import { useState } from "react";

export const STUDY_STATUSES = [
  { key: "active", label: "Active", pill: "pill-ok" },
  { key: "completed", label: "Completed", pill: "pill-gen" },
  { key: "lost_to_follow_up", label: "Lost to follow-up", pill: "pill-warn" },
  { key: "discontinued", label: "Discontinued", pill: "pill-bad" },
] as const;

export type StudyStatus = (typeof STUDY_STATUSES)[number]["key"];

/** Lists only tag the unusual case; pass `showActive` where "Active" matters too. */
export function StudyStatusPill({ status, note, showActive = false, className = "" }: {
  status?: string | null;
  note?: string | null;
  showActive?: boolean;
  className?: string;
}) {
  const entry = STUDY_STATUSES.find((s) => s.key === (status || "active"));
  if (!entry || (entry.key === "active" && !showActive)) return null;
  return (
    <span className={`pill ${entry.pill} ${className}`} title={note ?? undefined}>
      {entry.label}
    </span>
  );
}

export function SetStatusDialog({ userId, name, status, note, onClose, onSaved }: {
  userId: string;
  name: string;
  status: string;
  note: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [choice, setChoice] = useState(status);
  const [reason, setReason] = useState(note);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(`/api/users/${encodeURIComponent(userId)}/status`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: choice, note: reason }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(typeof data.detail === "string" ? data.detail : "Could not save the status");
      }
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the status");
      setSaving(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
      onClick={(e) => { if (e.target === e.currentTarget && !saving) onClose(); }}
    >
      <div role="dialog" aria-label={`Status of ${name}`} className="w-full max-w-sm space-y-4 rounded-xl border bg-background p-6 shadow-lg">
        <div>
          <p className="text-base font-semibold">Participant status</p>
          <p className="text-sm text-muted-foreground">{name}</p>
        </div>
        <div className="grid grid-cols-2 gap-2">
          {STUDY_STATUSES.map((s) => (
            <button key={s.key} type="button" onClick={() => setChoice(s.key)} className={`chip ${choice === s.key ? "chip-on" : ""}`}>
              {s.label}
            </button>
          ))}
        </div>
        <label className="block text-sm font-medium">
          Reason (optional)
          <input
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={300}
            className="mt-1 h-10 w-full rounded-xl border bg-card px-3 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30"
          />
        </label>
        {choice !== "active" && (
          <p className="text-sm text-muted-foreground">No new meal plans will be made for this participant until they are set to Active again.</p>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} disabled={saving} className="btn btn-line">Cancel</button>
          <button type="button" onClick={save} disabled={saving} className="btn btn-solid">{saving ? "Saving..." : "Save"}</button>
        </div>
      </div>
    </div>
  );
}
