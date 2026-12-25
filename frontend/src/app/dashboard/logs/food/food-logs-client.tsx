"use client";

import { useEffect, useState, useCallback, useMemo } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Pencil,
  X,
  Check,
  Minus,
  AlertTriangle,
  Trash2,
  Search,
} from "lucide-react";
import { ImageReviewModal, type MealImageReview } from "@/components/image-review-modal";
import { formatIST, resizedImageUrl } from "@/lib/utils";
import { useReviewsMap } from "@/lib/use-reviews";
import { RecruitedBy } from "@/components/recruited-by";
import { StudyStatusPill } from "@/components/participant-status";

// ─── Types ───────────────────────────────────────────────────────────────────

type ParticipantSummary = {
  user_id: string;
  participant_id: string | null;
  display_name: string | null;
  total_logged: number;
  compliance_pct: number | null;
  last_logged_date: string | null;
  recruited_by?: string | null;
  status?: string;
  can_manage?: boolean;
};

export type FoodLogParticipantSummary = ParticipantSummary;

type CohortFilter = "actual" | "test";

function isTestParticipant(participantId: string | null) {
  return participantId?.toUpperCase().startsWith("P") ?? false;
}

function isActualParticipant(participantId: string | null) {
  return !isTestParticipant(participantId);
}

type PlanItem = {
  Pkey?: number;
  Date?: string;
  Timings?: string;
  Food_Name?: string;
  Food_Name_desc?: string;
  Food_Qty?: number;
  R_desc?: string;
  Energy_kcal?: number;
};

type LogItem = {
  ID: string;
  Date?: string;
  meal_slot?: string;
  Food_Name?: string;
  Food_Name_desc?: string;
  Food_Qty?: number | string;
  R_desc?: string;
  Energy_Kcal?: number;
  notes?: string;
  image_url_pre?: string;
  image_url_post?: string;
  created_at?: string;
  Time?: string;
};

type ParticipantData = {
  participant: {
    user_id: string;
    participant_id: string | null;
    display_name: string | null;
  };
  dates: string[];
  plan: PlanItem[];
  logs: LogItem[];
};

export type FoodLogParticipantData = ParticipantData;

type SlotStatus = "as_planned" | "modified" | "skipped" | "not_logged" | "pending";

// ─── Helpers ─────────────────────────────────────────────────────────────────

const SLOTS = ["breakfast", "lunch", "dinner", "snacks"] as const;

const SLOT_META: Record<string, { label: string }> = {
  breakfast: { label: "Breakfast" },
  lunch: { label: "Lunch" },
  dinner: { label: "Dinner" },
  snacks: { label: "Snacks" },
};

function getPlanForSlot(plan: PlanItem[], date: string, slot: string): PlanItem[] {
  return plan.filter(
    (p) => p.Date?.slice(0, 10) === date && (p.Timings ?? "").toLowerCase() === slot
  );
}

function getLogsForSlot(logs: LogItem[], date: string, slot: string): LogItem[] {
  return logs.filter(
    (l) => (l.Date ?? "")?.slice(0, 10) === date && l.meal_slot?.toLowerCase() === slot
  );
}

function slotStatus(planItems: PlanItem[], slotLogs: LogItem[]): SlotStatus {
  if (slotLogs.length === 0) return "not_logged";
  const skipped = slotLogs.every((l) => l.notes === "skipped" || (!l.Food_Name && !l.Food_Name_desc));
  if (skipped) return "skipped";
  // A photo nobody has reviewed yet: what was eaten is not known.
  if (slotLogs.some((l) => l.notes === "pending_review")) return "pending";
  const loggedCodes = new Set(slotLogs.map((l) => l.Food_Name_desc).filter(Boolean));
  const plannedCodes = new Set(planItems.map((p) => p.Food_Name_desc).filter(Boolean));
  const asPlanned =
    loggedCodes.size > 0 &&
    loggedCodes.size === plannedCodes.size &&
    [...loggedCodes].every((c) => plannedCodes.has(c));
  return asPlanned ? "as_planned" : "modified";
}

function todayIST(): string {
  return new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
}

function defaultDateIndex(dates: string[]): number {
  if (dates.length === 0) return 0;
  const today = todayIST();
  const idx = dates.findIndex((d) => d <= today);
  return idx === -1 ? dates.length - 1 : idx;
}

function isoWeek(dateStr: string): number {
  const d = new Date(dateStr);
  const tmp = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  tmp.setDate(tmp.getDate() + 3 - ((tmp.getDay() + 6) % 7));
  const week1 = new Date(tmp.getFullYear(), 0, 4);
  return 1 + Math.round(((tmp.getTime() - week1.getTime()) / 86400000 - 3 + ((week1.getDay() + 6) % 7)) / 7);
}

function fmt(n: number | string | undefined): string {
  if (n === undefined || n === null) return "—";
  const num = typeof n === "string" ? parseFloat(n) : n;
  if (isNaN(num)) return "—";
  return num % 1 === 0 ? String(num) : num.toFixed(1);
}

function totalKcal(items: PlanItem[]): number {
  return items.reduce((s, p) => s + (p.Energy_kcal ?? 0), 0);
}

function totalKcalLog(items: LogItem[]): number {
  return items.reduce((s, l) => s + (l.Energy_Kcal ?? 0), 0);
}

// ─── Sub-components ──────────────────────────────────────────────────────────

function StatusBadge({ status }: { status: SlotStatus }) {
  const cfg = {
    as_planned: { label: "As planned",  cls: "pill-ok" },
    modified:   { label: "Modified",    cls: "pill-warn" },
    skipped:    { label: "Skipped",     cls: "pill-bad" },
    pending:    { label: "Pending review", cls: "pill-warn" },
    not_logged: { label: "Not logged",  cls: "pill-mut" },
  };
  const { label, cls } = cfg[status];
  return <span className={`pill ${cls}`}>{label}</span>;
}

function ComplianceBar({ pct, active = false }: { pct: number | null; active?: boolean }) {
  const value = pct ?? 0;
  const color = active ? "bg-primary-foreground" : value >= 75 ? "bg-emerald-500" : value >= 50 ? "bg-amber-400" : "bg-red-500";
  return (
    <div className={`h-1 flex-1 overflow-hidden rounded-full ${active ? "bg-primary-foreground/25" : "bg-muted"}`}>
      <div className={`h-full rounded-full ${color}`} style={{ width: `${value}%` }} />
    </div>
  );
}

// ─── Edit modal ──────────────────────────────────────────────────────────────

type EditState = {
  slot: string;
  date: string;
  logs: LogItem[];
};

function EditModal({
  state,
  onClose,
  onSaved,
  onDeleted,
}: {
  state: EditState;
  onClose: () => void;
  onSaved: (updated: LogItem[]) => void;
  onDeleted: (id: string) => void;
}) {
  type FieldMap = Record<string, { food_qty: string; notes: string }>;

  const [fields, setFields] = useState<FieldMap>(() => {
    const m: FieldMap = {};
    for (const l of state.logs) {
      m[l.ID] = {
        food_qty: fmt(l.Food_Qty),
        notes: l.notes ?? "",
      };
    }
    return m;
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deletedIds, setDeletedIds] = useState<Set<string>>(new Set());

  function setField<K extends keyof FieldMap[string]>(id: string, key: K, val: FieldMap[string][K]) {
    setFields((prev) => ({ ...prev, [id]: { ...prev[id], [key]: val } }));
  }

  async function deleteEntry(id: string) {
    setDeletingId(id);
    setError(null);
    try {
      const res = await fetch(`/api/logs/food/entry/${id}`, {
        method: "DELETE",
      });
      if (!res.ok && res.status !== 204) {
        const d = await res.json().catch(() => ({}));
        throw new Error((d as { detail?: string }).detail ?? "Delete failed");
      }
      setDeletedIds((prev) => new Set([...prev, id]));
      setFields((prev) => { const next = { ...prev }; delete next[id]; return next; });
      setConfirmDeleteId(null);
      onDeleted(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unknown error");
    } finally {
      setDeletingId(null);
    }
  }

  async function save() {
    setSaving(true);
    setError(null);
    try {
      const results: LogItem[] = [];
      for (const [id, f] of Object.entries(fields)) {
        const body: Record<string, unknown> = {
          notes: f.notes || null,
          food_qty: f.food_qty || null,
        };
        const res = await fetch(`/api/logs/food/entry/${id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        if (!res.ok) {
          const d = await res.json().catch(() => ({}));
          throw new Error((d as { detail?: string }).detail ?? "Save failed");
        }
        const updated = await res.json();
        results.push(updated as LogItem);
      }
      onSaved(results);
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unknown error");
    } finally {
      setSaving(false);
    }
  }

  const visibleLogs = state.logs.filter((l) => !deletedIds.has(l.ID));

  const slotMeta = SLOT_META[state.slot] ?? SLOT_META.breakfast;
  const dateLabel = formatIST(state.date, {
    weekday: "long", day: "numeric", month: "long", year: "numeric",
  });

  return (
    <div
      className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-center justify-center p-6"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="bg-background w-full max-w-lg max-h-[90vh] rounded-2xl shadow-2xl flex flex-col overflow-hidden">
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-4 border-b">
          <div>
            <p className="font-semibold text-sm">Edit {slotMeta.label} log</p>
            <p className="text-xs text-muted-foreground mt-0.5">{dateLabel}</p>
          </div>
          <button onClick={onClose} className="p-1.5 rounded-md hover:bg-muted transition-colors text-muted-foreground">
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-auto p-5 space-y-4">
          {visibleLogs.length === 0 && (
            <p className="text-sm text-muted-foreground text-center py-4">No log entries to edit.</p>
          )}
          {visibleLogs.map((l) => {
            const f = fields[l.ID];
            if (!f) return null;
            const isConfirming = confirmDeleteId === l.ID;
            const isDeleting = deletingId === l.ID;
            return (
              <div key={l.ID} className="rounded-xl border p-4 space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <p className="text-sm font-medium truncate">{l.Food_Name ?? "—"}</p>
                  {isConfirming ? (
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-[11px] text-red-500 font-medium">Delete?</span>
                      <button
                        onClick={() => deleteEntry(l.ID)}
                        disabled={isDeleting}
                        className="rounded-md bg-red-500 text-white px-2 py-0.5 text-[11px] font-semibold hover:bg-red-600 disabled:opacity-50 transition-colors"
                      >
                        {isDeleting ? "…" : "Yes"}
                      </button>
                      <button
                        onClick={() => setConfirmDeleteId(null)}
                        className="rounded-md border px-2 py-0.5 text-[11px] font-semibold hover:bg-muted transition-colors"
                      >
                        No
                      </button>
                    </div>
                  ) : (
                    <button
                      onClick={() => setConfirmDeleteId(l.ID)}
                      className="p-1 rounded-md text-muted-foreground hover:text-red-500 hover:bg-red-50 dark:hover:bg-red-950/30 transition-colors shrink-0"
                      title="Delete entry"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <p className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wide mb-1">Quantity (servings)</p>
                    <input
                      type="number"
                      step="0.1"
                      min="0"
                      value={f.food_qty === "—" ? "" : f.food_qty}
                      onChange={(e) => setField(l.ID, "food_qty", e.target.value)}
                      placeholder="e.g. 1.5"
                      className="w-full rounded-lg border bg-background px-3 py-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring"
                    />
                  </div>
                  <div>
                    <p className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wide mb-1">Notes</p>
                    <input
                      type="text"
                      value={f.notes}
                      onChange={(e) => setField(l.ID, "notes", e.target.value)}
                      placeholder="e.g. ate less"
                      className="w-full rounded-lg border bg-background px-3 py-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring"
                    />
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Footer */}
        <div className="px-5 py-4 border-t bg-muted/20 space-y-2">
          {error && <p className="text-xs text-red-500 text-center">{error}</p>}
          <div className="flex gap-2">
            <button
              onClick={onClose}
              className="flex-1 rounded-lg border py-2.5 text-xs font-semibold hover:bg-muted transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={save}
              disabled={saving || visibleLogs.length === 0}
              className="flex-1 rounded-lg bg-primary text-primary-foreground py-2.5 text-xs font-semibold hover:bg-primary/90 transition-colors disabled:opacity-50"
            >
              {saving ? "Saving…" : "Save changes"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── Meal slot card ───────────────────────────────────────────────────────────

function MealSlotCard({
  slot,
  planItems,
  logItems,
  reviewsForSlot,
  onEdit,
  onOpenReview,
  canEdit,
}: {
  slot: string;
  planItems: PlanItem[];
  logItems: LogItem[];
  reviewsForSlot: MealImageReview[];
  onEdit: () => void;
  onOpenReview: () => void;
  canEdit: boolean;
}) {
  const meta = SLOT_META[slot] ?? SLOT_META.breakfast;
  const status = slotStatus(planItems, logItems);
  const planKcal = totalKcal(planItems);
  const logKcal = totalKcalLog(logItems);

  const firstReview = reviewsForSlot[0] ?? null;
  const reviewStatus = firstReview?.review_status;
  const isProcessing = firstReview?.tracked_foods_by_ai === "__processing__";
  const photos = reviewsForSlot
    .flatMap((r) => [r.pre_image_id, r.post_image_id])
    .filter((url): url is string => Boolean(url));

  return (
    <div className="panel">
      {/* Slot header */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted px-[18px] py-2.5">
        <span className="text-base font-bold">{meta.label}</span>
        <div className="flex min-h-9 items-center gap-3">
          {firstReview && (
            <span className="text-[13px] text-muted-foreground">
              Image: {isProcessing ? "processing" : (reviewStatus ?? "pending")}
            </span>
          )}
          <StatusBadge status={status} />
          {canEdit && logItems.length > 0 && (
            <button
              onClick={onEdit}
              className="btn btn-line h-9 w-9 px-0"
              title="Edit log"
              aria-label="Edit log"
            >
              <Pencil className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {/* Two-column body */}
      <div className="grid flex-1 grid-cols-2 divide-x text-sm">

        {/* Planned column */}
        <div className="flex flex-col gap-2.5 bg-muted/30 px-[18px] py-3.5">
          <p className="text-xs font-bold uppercase tracking-wide text-muted-foreground">Planned</p>
          {planItems.length === 0 ? (
            <p className="text-muted-foreground italic">No plan for this slot</p>
          ) : (
            <>
              {planItems.map((p, i) => (
                <div key={p.Pkey ?? i} className="flex items-baseline justify-between gap-2">
                  <span className="min-w-0 break-words">{p.Food_Name ?? "—"}</span>
                  <span className="text-muted-foreground shrink-0 tabular-nums">
                    {fmt(p.Food_Qty)} {p.R_desc ?? "srv"}
                  </span>
                </div>
              ))}
              {planKcal > 0 && (
                <p className="mt-auto border-t pt-2.5 font-bold">
                  {Math.round(planKcal)} kcal
                </p>
              )}
            </>
          )}
        </div>

        {/* Logged column */}
        <div className="flex flex-col gap-2.5 px-[18px] py-3.5">
          <p className="text-xs font-bold uppercase tracking-wide text-muted-foreground">Logged</p>

          {status === "not_logged" && (
            <div className="flex items-center gap-1.5 text-muted-foreground italic">
              <Minus className="h-3.5 w-3.5 shrink-0" />
              <span>Not logged</span>
            </div>
          )}

          {status === "skipped" && (
            <div className="flex items-center gap-1.5 text-red-500">
              <X className="h-3.5 w-3.5 shrink-0" />
              <span className="font-medium">Skipped</span>
            </div>
          )}

          {status === "as_planned" && (
            <>
              <div className="flex items-center gap-1.5 text-emerald-600">
                <Check className="h-3.5 w-3.5 shrink-0" />
                <span className="font-medium">Ate as planned</span>
              </div>
              {logItems[0]?.Time && (
                <p className="text-[13px] text-muted-foreground">
                  at {logItems[0].Time.slice(0, 5)}
                </p>
              )}
            </>
          )}

          {status === "pending" && (
            <p className="text-muted-foreground italic">Photo waiting to be reviewed</p>
          )}

          {(status === "modified" || status === "pending") && (
            <>
              {logItems.filter((l) => status === "modified" || l.notes !== "pending_review").map((l, i, shown) => (
                <div key={l.ID} className="space-y-1">
                  {l.Food_Name && (
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="min-w-0 break-words">{l.Food_Name}</span>
                      {l.Food_Qty && (
                        <span className="text-muted-foreground shrink-0 tabular-nums">
                          {fmt(l.Food_Qty)} {l.R_desc ?? "srv"}
                        </span>
                      )}
                    </div>
                  )}
                  {l.notes && l.notes !== "changed" && (
                    <p className="text-muted-foreground italic">&ldquo;{l.notes}&rdquo;</p>
                  )}
                  {i < shown.length - 1 && <div className="border-t my-1" />}
                </div>
              ))}
            </>
          )}

          {photos.length > 0 && (
            <div className="flex gap-2">
              {photos.map((url) => (
                <button
                  key={url}
                  type="button"
                  onClick={onOpenReview}
                  title="Open image review"
                  className="min-w-0 max-w-[360px] flex-1 cursor-pointer overflow-hidden rounded-[10px] border"
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={resizedImageUrl(url, 720) ?? undefined} alt={`${meta.label} photo`} loading="lazy" className="h-[170px] w-full object-cover" />
                </button>
              ))}
            </div>
          )}

          {(status === "as_planned" || status === "modified" || status === "pending") && logKcal > 0 && (
            <p className="mt-auto border-t pt-2.5 font-bold">{Math.round(logKcal)} kcal</p>
          )}
        </div>
      </div>
    </div>
  );
}

// ─── Participant rail ─────────────────────────────────────────────────────

function ParticipantRail({
  participants,
  selectedId,
  onSelect,
  showCohortSwitch,
  cohortFilter,
  onCohortChange,
  actualCount,
  testCount,
}: {
  participants: ParticipantSummary[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  showCohortSwitch: boolean;
  cohortFilter: CohortFilter;
  onCohortChange: (cohort: CohortFilter) => void;
  actualCount: number;
  testCount: number;
}) {
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return participants;
    return participants.filter(
      (p) =>
        (p.display_name ?? "").toLowerCase().includes(q) ||
        (p.participant_id ?? "").toLowerCase().includes(q)
    );
  }, [participants, query]);

  return (
    <aside className="panel max-h-[28rem] min-h-0 p-3 lg:sticky lg:top-0 lg:h-[calc(100vh-11rem)] lg:max-h-none">
      <div className="mb-2.5 shrink-0 px-0.5">
        <p className="text-base font-bold">Participants</p>
        <p className="text-[13px] text-muted-foreground">{participants.length} in food logs</p>
      </div>
      {showCohortSwitch && (
        <div className="mb-3 inline-flex w-full shrink-0 rounded-xl border bg-background/60 p-1">
          {[
            { key: "actual" as const, label: "Actual", count: actualCount },
            { key: "test" as const, label: "Test", count: testCount },
          ].map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => onCohortChange(item.key)}
              className={`flex-1 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
                cohortFilter === item.key
                  ? "bg-primary text-primary-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {item.label}
              <span className="ml-2 opacity-75">{item.count}</span>
            </button>
          ))}
        </div>
      )}
      <div className="relative mb-3 shrink-0">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search participant"
          className="h-10 w-full rounded-xl border border-[#bcd6c8] bg-white pl-9 pr-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring/30 dark:border-border dark:bg-background"
        />
      </div>
      <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">
        {filtered.length === 0 && (
          <p className="rounded-xl border border-dashed px-3 py-6 text-center text-xs text-muted-foreground">No participants found</p>
        )}
        {filtered.map((p) => {
          const active = p.user_id === selectedId;
          return (
            <button
              key={p.user_id}
              type="button"
              onClick={() => onSelect(p.user_id)}
              className={`w-full cursor-pointer rounded-xl px-3 py-2 text-left transition-colors ${
                active ? "bg-primary text-primary-foreground" : "hover:bg-muted"
              }`}
            >
              <div className="flex items-baseline gap-2.5">
                <span className="shrink-0 font-mono text-[13px] font-semibold">{p.participant_id ?? p.user_id}</span>
                <span className="min-w-0 flex-1 truncate text-sm">{p.display_name}</span>
                <StudyStatusPill status={p.status} />
                <RecruitedBy name={p.recruited_by} />
                <span className={`shrink-0 text-sm font-bold tabular-nums ${active ? "" : p.compliance_pct === null ? "text-muted-foreground" : p.compliance_pct >= 75 ? "text-emerald-700 dark:text-emerald-400" : p.compliance_pct >= 50 ? "text-amber-700 dark:text-amber-400" : "text-red-700 dark:text-red-400"}`}>
                  {p.compliance_pct !== null ? `${p.compliance_pct}%` : "—"}
                </span>
              </div>
              <div className="mt-1 flex items-center gap-2.5">
                <ComplianceBar pct={p.compliance_pct} active={active} />
                {p.last_logged_date && (
                  <span className={`shrink-0 text-xs ${active ? "text-primary-foreground/80" : "text-muted-foreground"}`}>
                    Last log {formatIST(p.last_logged_date, { day: "numeric", month: "short" })}
                  </span>
                )}
              </div>
            </button>
          );
        })}
      </div>
    </aside>
  );
}

// ─── Main page ────────────────────────────────────────────────────────────────

export function FoodLogsClient({
  initialParticipants,
  initialIsAdmin,
  initialSelectedId,
  initialParticipantData,
  initialReviewsMap,
  initialError = false,
}: {
  initialParticipants: ParticipantSummary[];
  initialIsAdmin: boolean;
  initialSelectedId: string | null;
  initialParticipantData: ParticipantData | null;
  initialReviewsMap: Record<string, MealImageReview>;
  initialError?: boolean;
}) {
  const [participants, setParticipants] = useState<ParticipantSummary[]>(initialParticipants);
  const [isAdmin] = useState(initialIsAdmin);
  const [cohortFilter, setCohortFilter] = useState<CohortFilter>("actual");
  const [selectedId, setSelectedId] = useState<string | null>(initialSelectedId);
  const [participantDataById, setParticipantDataById] = useState<Record<string, ParticipantData>>(() => {
    if (!initialSelectedId || !initialParticipantData) return {};
    return { [initialSelectedId]: initialParticipantData };
  });
  const [loadingData, setLoadingData] = useState(false);
  const [dateIndex, setDateIndex] = useState(() => defaultDateIndex(initialParticipantData?.dates ?? []));
  const [editState, setEditState] = useState<EditState | null>(null);
  const [reviewState, setReviewState] = useState<{ reviews: MealImageReview[]; slotLabel: string; dateLabel: string; participantId: string } | null>(null);
  const { map: fetchedReviewsMap } = useReviewsMap(selectedId);
  const reviewsMap = Object.keys(fetchedReviewsMap).length > 0 ? fetchedReviewsMap : initialReviewsMap;
  const [loadError] = useState(initialError);

  useEffect(() => {
    if (!selectedId) return;
    const cached = participantDataById[selectedId];
    setDateIndex(cached ? defaultDateIndex(cached.dates) : 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  // Load participant data when selection changes
  useEffect(() => {
    if (!selectedId) return;
    if (participantDataById[selectedId]) return;
    // This effect owns the async participant-detail request, including its loading state.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoadingData(true);
    setDateIndex(0);
    fetch(`/api/logs/food/${selectedId}`)
      .then((r) => r.ok ? r.json() : null)
      .then((d) => {
        if (d) {
          const data = d as ParticipantData;
          setParticipantDataById((prev) => ({ ...prev, [selectedId]: data }));
          setDateIndex(defaultDateIndex(data.dates));
        }
      })
      .finally(() => setLoadingData(false));
  }, [participantDataById, selectedId]);

  const participantData = selectedId ? participantDataById[selectedId] ?? null : null;
  const detailLoading = loadingData || Boolean(selectedId && !participantData);

  const dates = participantData?.dates ?? [];
  const currentDate = dates[dateIndex] ?? null;

  const daySlotData = useMemo(() => {
    if (!participantData || !currentDate) return [];
    const { plan, logs } = participantData;
    return SLOTS.map((slot) => ({
      slot,
      planItems: getPlanForSlot(plan, currentDate, slot),
      logItems: getLogsForSlot(logs, currentDate, slot),
    })).filter((s) => s.planItems.length > 0 || s.logItems.length > 0);
  }, [participantData, currentDate]);

  // Image reviews now come from the shared SWR cache (useReviewsMap above)
  // instead of a one-shot fetch into local state -- this keeps them in sync
  // with actions taken from the /dashboard/feedback page's review modal,
  // which previously had no way to reach this page's copy of the data.

  const actualParticipants = useMemo(
    () => participants.filter((p) => isActualParticipant(p.participant_id)),
    [participants]
  );
  const testParticipants = useMemo(
    () => participants.filter((p) => isTestParticipant(p.participant_id)),
    [participants]
  );
  const visibleParticipants = isAdmin && cohortFilter === "test" ? testParticipants : actualParticipants;

  useEffect(() => {
    if (visibleParticipants.length === 0) {
      // Keep the detail pane aligned with the selected cohort.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setSelectedId(null);
      return;
    }
    if (!selectedId || !visibleParticipants.some((p) => p.user_id === selectedId)) {
      // Cohort changes should immediately focus the first participant in that group.
      setSelectedId(visibleParticipants[0].user_id);
    }
  }, [selectedId, visibleParticipants]);


  const handleDeleted = useCallback((id: string) => {
    if (!selectedId) return;
    setParticipantDataById((prev) => {
      const current = prev[selectedId];
      if (!current) return prev;
      return { ...prev, [selectedId]: { ...current, logs: current.logs.filter((l) => l.ID !== id) } };
    });
  }, [selectedId]);

  const handleSaved = useCallback((updated: LogItem[]) => {
    if (!selectedId) return;
    setParticipantDataById((prev) => {
      const current = prev[selectedId];
      if (!current) return prev;
      const logs = current.logs.map((l) => {
        const u = updated.find((u) => u.ID === l.ID);
        return u ? { ...l, ...u } : l;
      });
      const newItems = updated.filter((u) => !current.logs.some((l) => l.ID === u.ID));
      return { ...prev, [selectedId]: { ...current, logs: [...logs, ...newItems] } };
    });
    // Also update participant summary compliance
    setParticipants((prev) =>
      prev.map((p) => {
        if (p.user_id !== selectedId) return p;
        return p; // recalc would need full data; good enough for now
      })
    );
  }, [selectedId]);

  // ─── Loading skeleton ────────────────────────────────────────────────────

  return (
    <>
      {editState && (
        <EditModal
          state={editState}
          onClose={() => setEditState(null)}
          onSaved={handleSaved}
          onDeleted={handleDeleted}
        />
      )}

      {reviewState && (
        <ImageReviewModal
          readOnly={participants.find((p) => p.user_id === selectedId)?.can_manage === false}
          reviews={reviewState.reviews}
          slotLabel={reviewState.slotLabel}
          dateLabel={reviewState.dateLabel}
          participantId={reviewState.participantId}
          token=""
          onClose={() => setReviewState(null)}
          onUpdated={() => {}}
        />
      )}

      <div className="page">
        <div>
          <h1 className="page-title">Food Logs</h1>
          <p className="page-sub">
            Dietary overview: plan vs actual intake for each participant.
          </p>
        </div>

        {loadError ? (
          <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
            Failed to load food logs.
          </div>
        ) : participants.length === 0 ? (
          <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-24 text-center">
            <AlertTriangle className="h-8 w-8 text-muted-foreground mb-3" />
            <p className="text-base font-medium">No participants yet</p>
            <p className="mt-1 text-sm text-muted-foreground">
              Participants will appear here once they are added to the study.
            </p>
          </div>
        ) : (
          <div className="grid flex-1 gap-5 lg:grid-cols-[302px_minmax(0,1fr)]">
            <ParticipantRail
              participants={visibleParticipants}
              selectedId={selectedId}
              onSelect={setSelectedId}
              showCohortSwitch={isAdmin}
              cohortFilter={cohortFilter}
              onCohortChange={setCohortFilter}
              actualCount={actualParticipants.length}
              testCount={testParticipants.length}
            />

            {/* ─── Main panel ─── */}
            <div className="flex min-w-0 flex-col gap-3">
              {selectedId && (
                <>
                  {/* Participant, date navigator, overall compliance */}
                  <div className="grid items-center gap-3 md:grid-cols-[1fr_auto_1fr]">
                    <div>
                      {participantData && (
                        <>
                          <p className="text-lg font-bold">
                            {participantData.participant.display_name ??
                              participantData.participant.participant_id ??
                              participantData.participant.user_id}
                          </p>
                          <p className="font-mono text-[13px] text-muted-foreground">
                            {participantData.participant.participant_id ?? participantData.participant.user_id}
                          </p>
                          <RecruitedBy name={participants.find((p) => p.user_id === participantData.participant.user_id)?.recruited_by} />
                        </>
                      )}
                    </div>

                    {dates.length > 0 && currentDate ? (
                      <div className="flex items-center justify-center gap-4">
                        <button
                          onClick={() => setDateIndex((i) => Math.min(dates.length - 1, i + 1))}
                          disabled={dateIndex >= dates.length - 1}
                          aria-label="Previous day"
                          className="btn btn-line h-11 w-11 px-0 disabled:opacity-30"
                        >
                          <ChevronLeft className="h-5 w-5" />
                        </button>
                        <div className="min-w-56 text-center">
                          <p className="text-base font-bold">
                            {formatIST(currentDate, {
                              weekday: "long", day: "numeric", month: "long", year: "numeric",
                            })}
                          </p>
                          <p className="text-[13px] text-muted-foreground">
                            {dateIndex + 1} of {dates.length} days · Week {isoWeek(currentDate)}
                          </p>
                        </div>
                        <button
                          onClick={() => setDateIndex((i) => Math.max(0, i - 1))}
                          disabled={dateIndex === 0}
                          aria-label="Next day"
                          className="btn btn-line h-11 w-11 px-0 disabled:opacity-30"
                        >
                          <ChevronRight className="h-5 w-5" />
                        </button>
                      </div>
                    ) : (
                      <div />
                    )}

                    <div className="flex items-center justify-end gap-3">
                      {participantData && (() => {
                        const s = participants.find((p) => p.user_id === selectedId);
                        return s && s.compliance_pct !== null ? (
                          <>
                            <p className="text-right text-[13px] leading-tight text-muted-foreground">
                              Overall<br />{s.total_logged} meal slots logged
                            </p>
                            <p className="text-3xl font-bold tabular-nums">{s.compliance_pct}%</p>
                          </>
                        ) : null;
                      })()}
                    </div>
                  </div>

                  {/* Loading state */}
                  {detailLoading && (
                    <div className="space-y-3">
                      {[1, 2, 3, 4].map((i) => (
                        <div key={i} className="h-28 rounded-xl border bg-muted/30 animate-pulse" />
                      ))}
                    </div>
                  )}

                  {/* No data */}
                  {!detailLoading && participantData && dates.length === 0 && (
                    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-16 text-center">
                      <p className="text-sm font-medium">No logs or plan found</p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        This participant has no diet recall entries yet.
                      </p>
                    </div>
                  )}

                  {/* Meal slot cards for the day */}
                  {!detailLoading && currentDate && (
                    <div className="grid flex-1 gap-3.5 [grid-template-columns:repeat(auto-fit,minmax(min(max(440px,calc(50%-7px)),100%),1fr))]">
                      {daySlotData.map(({ slot, planItems, logItems }) => {
                        const reviewsForSlot = logItems
                          .map((l) => reviewsMap[l.ID])
                          .filter((r): r is MealImageReview => !!r);
                        return (
                          <MealSlotCard
                            key={slot}
                            slot={slot}
                            planItems={planItems}
                            logItems={logItems}
                            reviewsForSlot={reviewsForSlot}
                            onEdit={() =>
                              setEditState({ slot, date: currentDate, logs: logItems })
                            }
                            canEdit={participants.find((p) => p.user_id === selectedId)?.can_manage !== false}
                            onOpenReview={() =>
                              setReviewState({
                                reviews: reviewsForSlot,
                                slotLabel: SLOT_META[slot]?.label ?? slot,
                                dateLabel: formatIST(currentDate, { weekday: "long", day: "numeric", month: "long" }),
                                participantId: participantData?.participant.participant_id ?? selectedId,
                              })
                            }
                          />
                        );
                      })}

                      {daySlotData.length === 0 && (
                        <div className="col-span-full flex items-center justify-center rounded-xl border border-dashed py-12">
                          <p className="text-sm text-muted-foreground">
                            No plan or logs for this date.
                          </p>
                        </div>
                      )}
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </>
  );
}
