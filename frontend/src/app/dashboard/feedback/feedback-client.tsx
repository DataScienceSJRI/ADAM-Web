"use client";

import { useEffect, useState, useCallback, useMemo, useRef } from "react";
import { AlertTriangle, ChevronLeft, ChevronRight, Trash2 } from "lucide-react";
import { ImageReviewModal, type MealImageReview } from "@/components/image-review-modal";
import { MealTicks, phoneMeal } from "@/components/photo-meal";
import { formatIST, resizedImageUrl } from "@/lib/utils";
import {
  useReviews,
  useReviewsSummary,
  patchReviewsLocally,
  patchSummaryCounts,
  type ReviewGroup,
  type ReviewSummary,
} from "@/lib/use-reviews";

type Review = {
  id: string;
  user_id: string;
  diet_recall_id: string | null;
  pre_image_id: string | null;
  post_image_id: string | null;
  review_status: "pending" | "approved" | "rejected";
  tracked_foods_by_ai: string | null;
  reviewed_foods_by_human: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  meal_slot: string | null;
  participant_note: string | null;
};

type CohortFilter = "actual" | "test";

function isTestParticipant(participantId: string | null) {
  return participantId?.toUpperCase().startsWith("P") ?? false;
}

function isActualParticipant(participantId: string | null) {
  return !isTestParticipant(participantId);
}

type MealGroup = {
  key: string;
  meal_slot: string | null;
  date: string;
  pre: Review | null;
  post: Review | null;
};

function groupStatus(g: MealGroup): Review["review_status"] {
  const rows = [g.pre, g.post].filter(Boolean) as Review[];
  if (rows.some(r => r.review_status === "pending")) return "pending";
  if (rows.some(r => r.review_status === "rejected")) return "rejected";
  return "approved";
}

function groupReviews(reviews: Review[]): MealGroup[] {
  const map = new Map<string, MealGroup>();
  const sorted = [...reviews].sort((a, b) => a.created_at.localeCompare(b.created_at));
  for (const r of sorted) {
    const dateKey = r.created_at.slice(0, 10);
    const slotKey = (r.meal_slot ?? "").toLowerCase();
    const key = r.diet_recall_id ?? `${dateKey}_${slotKey}_${r.user_id}`;
    if (!map.has(key)) {
      map.set(key, { key, meal_slot: r.meal_slot, date: r.created_at, pre: null, post: null });
    }
    const g = map.get(key)!;
    if (r.pre_image_id && !g.pre) g.pre = r;
    else if (r.post_image_id && !g.post) g.post = r;
    else if (!g.pre) g.pre = r;
  }
  return Array.from(map.values()).sort((a, b) => b.date.localeCompare(a.date));
}

function daysAgo(dateStr: string): string {
  const diff = Math.floor((Date.now() - new Date(dateStr).getTime()) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "1d";
  return `${diff}d`;
}

function isoWeek(dateStr: string): number {
  const d = new Date(dateStr);
  const tmp = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  tmp.setDate(tmp.getDate() + 3 - (tmp.getDay() + 6) % 7);
  const week1 = new Date(tmp.getFullYear(), 0, 4);
  return 1 + Math.round(((tmp.getTime() - week1.getTime()) / 86400000 - 3 + (week1.getDay() + 6) % 7) / 7);
}

function MealSlotBadge({ slot }: { slot: string }) {
  return (
    <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium capitalize text-muted-foreground">
      {slot}
    </span>
  );
}

function StatusBadge({ status }: { status: Review["review_status"] }) {
  const styles = {
    pending: "bg-muted text-muted-foreground ring-1 ring-border",
    approved: "bg-[#D9F5EF] text-[#2F5D57] dark:bg-[#26352f] dark:text-[#D9F5EF]",
    rejected: "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-400",
  };
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${styles[status]}`}>
      {status}
    </span>
  );
}

// Indeterminate checkbox helper
function IndeterminateCheckbox({
  checked, indeterminate, onChange, className,
}: { checked: boolean; indeterminate: boolean; onChange: () => void; className?: string }) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { if (ref.current) ref.current.indeterminate = indeterminate; }, [indeterminate]);
  return (
    <input
      ref={ref}
      type="checkbox"
      checked={checked}
      onChange={onChange}
      className={`h-3.5 w-3.5 rounded border-muted-foreground/40 accent-primary cursor-pointer ${className ?? ""}`}
    />
  );
}

function mealGroupToReviews(g: MealGroup): MealImageReview[] {
  return [g.pre, g.post]
    .filter((r): r is Review => r !== null)
    .map(r => r as unknown as MealImageReview);
}

const PAGE_SIZE = 20;
const SLOT_ORDER: Record<string, number> = { breakfast: 0, lunch: 1, dinner: 2, snacks: 3 };

function FeedbackParticipantRail({
  participants,
  selectedId,
  onSelect,
  showCohortSwitch,
  cohortFilter,
  onCohortChange,
  actualCount,
  testCount,
}: {
  participants: ReviewSummary[];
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
    return participants.filter(pg =>
      (pg.display_name ?? "").toLowerCase().includes(q) ||
      (pg.participant_id ?? "").toLowerCase().includes(q)
    );
  }, [participants, query]);

  return (
    <aside className="flex max-h-[28rem] min-h-0 flex-col overflow-hidden rounded-2xl border bg-card/90 p-3 shadow-sm shadow-black/[0.03] lg:sticky lg:top-4 lg:h-[calc(100vh-8rem)] lg:max-h-none">
      <div className="mb-3 shrink-0">
        <p className="text-sm font-semibold">Participants</p>
        <p className="text-xs text-muted-foreground">{participants.length} with meal images</p>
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
              className={`flex-1 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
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
      <input
        type="text"
        value={query}
        onChange={e => setQuery(e.target.value)}
        placeholder="Search participant"
        className="mb-3 h-9 w-full shrink-0 rounded-xl border bg-background/70 px-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring/30"
      />
      <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">
        {filtered.length === 0 && (
          <p className="rounded-xl border border-dashed px-3 py-6 text-center text-xs text-muted-foreground">No participants found</p>
        )}
        {filtered.map(pg => {
          // total_count/reviewed_count come straight from the lightweight
          // summary endpoint now -- no need to hold every participant's
          // full review list just to compute this progress bar.
          const total = pg.total_count;
          const reviewed = pg.reviewed_count;
          const pct = total > 0 ? Math.round((reviewed / total) * 100) : 0;
          const active = pg.user_id === selectedId;
          return (
            <button
              key={pg.user_id}
              type="button"
              onClick={() => onSelect(pg.user_id)}
              className={`w-full rounded-xl px-3 py-2.5 text-left transition-colors ${
                active ? "bg-primary text-primary-foreground" : "hover:bg-muted"
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate font-mono text-xs font-semibold">{pg.participant_id ?? pg.user_id}</p>
                  {pg.display_name && (
                    <p className={`truncate text-xs ${active ? "text-primary-foreground/70" : "text-muted-foreground"}`}>
                      {pg.display_name}
                    </p>
                  )}
                </div>
                {pg.pending_count > 0 && (
                  <span className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-bold ${
                    active ? "bg-primary-foreground text-primary" : "bg-muted text-muted-foreground ring-1 ring-border"
                  }`}>
                    {pg.pending_count}
                  </span>
                )}
              </div>
              <div className="mt-2 flex items-center gap-1.5">
                <div className={`h-1 flex-1 overflow-hidden rounded-full ${active ? "bg-primary-foreground/25" : "bg-muted"}`}>
                  <div
                    className={`h-full rounded-full transition-all ${active ? "bg-primary-foreground" : "bg-primary"}`}
                    style={{ width: `${pct}%` }}
                  />
                </div>
                <span className={`shrink-0 text-[10px] tabular-nums ${active ? "text-primary-foreground/70" : "text-muted-foreground"}`}>
                  {reviewed}/{total}
                </span>
              </div>
            </button>
          );
        })}
      </div>
    </aside>
  );
}

export function FeedbackClient({
  initialSummary,
  initialSelectedGroup,
  initialIsAdmin,
  initialSelectedId,
  initialError = false,
}: {
  initialSummary: ReviewSummary[];
  initialSelectedGroup: ReviewGroup | null;
  initialIsAdmin: boolean;
  initialSelectedId: string | null;
  initialError?: boolean;
}) {
  const [isAdmin] = useState(initialIsAdmin);
  const [cohortFilter, setCohortFilter] = useState<CohortFilter>("actual");
  const [selectedId, setSelectedId] = useState<string | null>(initialSelectedId);
  const [statusFilter, setStatusFilter] = useState<"all" | "pending" | "approved" | "rejected">("all");
  const [dateIndex, setDateIndex] = useState(0);
  const [page, setPage] = useState(0);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const [bulkLoading, setBulkLoading] = useState(false);
  const [modalState, setModalState] = useState<{ reviews: MealImageReview[]; slotLabel: string; dateLabel: string; participantId: string } | null>(null);
  const [confirmDeleteKey, setConfirmDeleteKey] = useState<string | null>(null);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [pendingBulkAction, setPendingBulkAction] = useState<"approve" | "reject" | null>(null);

  // Cohort-wide but lightweight (no review bodies) -- drives the sidebar.
  const { data: summaryData } = useReviewsSummary(initialSummary);
  const summary = summaryData ?? initialSummary;

  // Full reviews for ONLY the selected participant. The initial selection's
  // data is seeded from SSR (no refetch on first paint); switching to a
  // DIFFERENT participant has no fallback for that new key, so it fetches
  // for real -- see the loading state below.
  const selectedFallback = selectedId === initialSelectedId && initialSelectedGroup ? [initialSelectedGroup] : undefined;
  const { data: selectedGroups, isLoading: selectedLoading } = useReviews(selectedId, selectedFallback);
  const selected: ReviewGroup | null = selectedGroups?.[0] ?? null;

  const handleBulkUpdated = useCallback((updates: Review[]) => {
    if (!selectedId || !selected) return;
    const newReviews = selected.reviews.map(r => {
      const match = updates.find(u => u.id === r.id);
      return (match ?? r) as unknown as MealImageReview;
    });
    const newGroups = groupReviews(newReviews as unknown as Review[]);
    const pending_count = newGroups.filter(g => groupStatus(g) === "pending").length;
    const total_count = newGroups.length;
    const reviewed_count = total_count - pending_count;
    patchReviewsLocally(selectedId, () => newReviews);
    patchSummaryCounts(selectedId, { pending_count, total_count, reviewed_count });
  }, [selectedId, selected]);

  const handleSingleUpdated = useCallback((updated: MealImageReview) => {
    handleBulkUpdated([updated as unknown as Review]);
  }, [handleBulkUpdated]);

  const handleGroupDeleted = useCallback((reviewIds: string[]) => {
    if (!selectedId || !selected) return;
    const newReviews = selected.reviews.filter(r => !reviewIds.includes((r as unknown as Review).id));
    const newGroups = groupReviews(newReviews as unknown as Review[]);
    const pending_count = newGroups.filter(g => groupStatus(g) === "pending").length;
    const total_count = newGroups.length;
    const reviewed_count = total_count - pending_count;
    patchReviewsLocally(selectedId, () => newReviews);
    patchSummaryCounts(selectedId, { pending_count, total_count, reviewed_count });
  }, [selectedId, selected]);

  async function deleteGroup(g: MealGroup) {
    setDeletingKey(g.key);
    try {
      const reviewIds = [...new Set([g.pre?.id, g.post?.id].filter((id): id is string => !!id))];
      const dietRecallId = g.pre?.diet_recall_id ?? g.post?.diet_recall_id ?? null;

      await Promise.all([
        ...reviewIds.map(id =>
          fetch(`/api/feedback/reviews/${id}`, {
            method: "DELETE",
          })
        ),
        ...(dietRecallId
          ? [fetch(`/api/logs/food/entry/${dietRecallId}`, {
              method: "DELETE",
            })]
          : []),
      ]);

      handleGroupDeleted(reviewIds);
      setSelectedKeys(prev => { const next = new Set(prev); next.delete(g.key); return next; });
      setConfirmDeleteKey(null);
    } finally {
      setDeletingKey(null);
    }
  }

  const actualParticipants = useMemo(
    () => summary.filter((p) => isActualParticipant(p.participant_id)),
    [summary]
  );
  const testParticipants = useMemo(
    () => summary.filter((p) => isTestParticipant(p.participant_id)),
    [summary]
  );
  const visibleParticipants = isAdmin && cohortFilter === "test" ? testParticipants : actualParticipants;

  useEffect(() => {
    if (visibleParticipants.length === 0) {
      // Keep the review pane aligned with the selected cohort.
      setSelectedId(null);
      return;
    }
    if (!selectedId || !visibleParticipants.some((p) => p.user_id === selectedId)) {
      const firstPending = visibleParticipants.find(g => g.pending_count > 0);
      // Cohort changes should immediately focus the highest-priority participant.
      setSelectedId((firstPending ?? visibleParticipants[0]).user_id);
    }
  }, [selectedId, visibleParticipants]);

  // Sidebar sorted by pending count descending
  const sortedParticipants = useMemo(
    () => [...visibleParticipants].sort((a, b) => b.pending_count - a.pending_count),
    [visibleParticipants]
  );

  const mealGroups = useMemo(
    () => groupReviews((selected?.reviews ?? []) as unknown as Review[]),
    [selected]
  );

  // Unique dates newest-first (index 0 = most recent)
  const uniqueDates = useMemo(() => {
    const days = [...new Set(mealGroups.map(g => g.date.slice(0, 10)))];
    return days.sort((a, b) => b.localeCompare(a));
  }, [mealGroups]);

  const currentDateStr = uniqueDates[dateIndex] ?? null;

  const dateGroups = useMemo(
    () => mealGroups.filter(g => g.date.slice(0, 10) === currentDateStr),
    [mealGroups, currentDateStr]
  );

  const displayGroups = useMemo(() => {
    const filtered = statusFilter === "all" ? dateGroups : dateGroups.filter(g => groupStatus(g) === statusFilter);
    return [...filtered].sort((a, b) => {
      const sa = groupStatus(a), sb = groupStatus(b);
      if (sa === "pending" && sb !== "pending") return -1;
      if (sb === "pending" && sa !== "pending") return 1;
      return (SLOT_ORDER[a.meal_slot?.toLowerCase() ?? ""] ?? 4) - (SLOT_ORDER[b.meal_slot?.toLowerCase() ?? ""] ?? 4);
    });
  }, [dateGroups, statusFilter]);

  // Reset to newest date when participant changes
  useEffect(() => { setDateIndex(0); setPage(0); setSelectedKeys(new Set()); setStatusFilter("all"); setPendingBulkAction(null); }, [selectedId]);
  useEffect(() => { setPage(0); setSelectedKeys(new Set()); setPendingBulkAction(null); }, [dateIndex, statusFilter]);

  const totalPages = Math.ceil(displayGroups.length / PAGE_SIZE);
  const pagedGroups = displayGroups.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);

  const allPageSelected = pagedGroups.length > 0 && pagedGroups.every(g => selectedKeys.has(g.key));
  const somePageSelected = pagedGroups.some(g => selectedKeys.has(g.key)) && !allPageSelected;

  const counts = useMemo(() => ({
    all: dateGroups.length,
    pending: dateGroups.filter(g => groupStatus(g) === "pending").length,
    approved: dateGroups.filter(g => groupStatus(g) === "approved").length,
    rejected: dateGroups.filter(g => groupStatus(g) === "rejected").length,
  }), [dateGroups]);

  function togglePageSelect() {
    if (allPageSelected) {
      setSelectedKeys(prev => { const next = new Set(prev); pagedGroups.forEach(g => next.delete(g.key)); return next; });
    } else {
      setSelectedKeys(prev => { const next = new Set(prev); pagedGroups.forEach(g => next.add(g.key)); return next; });
    }
  }

  function openModal(g: MealGroup) {
    setModalState({
      reviews: mealGroupToReviews(g),
      slotLabel: g.meal_slot ?? "Meal",
      dateLabel: formatIST(g.date, { weekday: "short", day: "numeric", month: "long", year: "numeric" }),
      participantId: selected?.participant_id ?? selected?.user_id ?? "",
    });
  }

  function jumpToFirstPending() {
    for (let di = 0; di < uniqueDates.length; di++) {
      const dayGroups = mealGroups.filter(g => g.date.slice(0, 10) === uniqueDates[di]);
      const pending = dayGroups.filter(g => groupStatus(g) === "pending");
      if (pending.length > 0) {
        setDateIndex(di);
        setStatusFilter("all");
        setPage(0);
        openModal(pending[0]);
        return;
      }
    }
  }

  // A meal read on the phone cannot be rejected; "No food" is set one at a time.
  const selectionHasPhoneMeal = displayGroups.some(
    g => selectedKeys.has(g.key) && !!phoneMeal(g.pre?.tracked_foods_by_ai),
  );

  async function doBulkAction(action: "approve" | "reject") {
    setPendingBulkAction(null);
    setBulkLoading(true);
    try {
      const targets = displayGroups.filter(g => selectedKeys.has(g.key));
      const allUpdates: Review[] = [];
      await Promise.all(targets.map(async g => {
        const rows = [g.pre, g.post].filter((r): r is Review => r !== null);
        const results = await Promise.all(
          rows.map(r =>
            fetch(`/api/feedback/reviews/${r.id}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ action, reviewed_foods_by_human: null }),
            }).then(res => res.ok ? (res.json() as Promise<Review>) : null)
          )
        );
        allUpdates.push(...results.filter((r): r is Review => r !== null));
      }));
      if (allUpdates.length > 0) {
        handleBulkUpdated(allUpdates);
        setSelectedKeys(new Set());
      }
    } finally {
      setBulkLoading(false);
    }
  }

  return (
    <>
      {modalState && (
        <ImageReviewModal
          reviews={modalState.reviews}
          slotLabel={modalState.slotLabel}
          dateLabel={modalState.dateLabel}
          participantId={modalState.participantId}
          token=""
          onClose={() => setModalState(null)}
          onUpdated={handleSingleUpdated}
        />
      )}

      {/* Bulk action bar */}
      {statusFilter === "pending" && selectedKeys.size > 0 && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-40 flex items-center gap-3 bg-background border rounded-xl px-5 py-3 shadow-xl">
          {pendingBulkAction ? (
            <>
              <span className="text-sm font-medium">
                {pendingBulkAction === "approve" ? "Approve" : "Reject"} {selectedKeys.size} selected?
              </span>
              <div className="w-px h-4 bg-border" />
              <button
                onClick={() => setPendingBulkAction(null)}
                disabled={bulkLoading}
                className="rounded-lg border px-4 py-1.5 text-xs font-semibold hover:bg-muted transition-colors disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={() => doBulkAction(pendingBulkAction)}
                disabled={bulkLoading}
                className={`rounded-lg text-white px-4 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 ${
                  pendingBulkAction === "approve" ? "bg-emerald-600 hover:bg-emerald-700" : "bg-red-600 hover:bg-red-700"
                }`}
              >
                {bulkLoading ? "Saving…" : "Confirm"}
              </button>
            </>
          ) : (
            <>
              <span className="text-sm font-medium tabular-nums">{selectedKeys.size} selected</span>
              <div className="w-px h-4 bg-border" />
              <button
                onClick={() => setPendingBulkAction("approve")}
                className="rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white px-4 py-1.5 text-xs font-semibold transition-colors"
              >
                Approve all
              </button>
              <button
                onClick={() => setPendingBulkAction("reject")}
                disabled={selectionHasPhoneMeal}
                title={selectionHasPhoneMeal ? "Phone meals are not rejected. Open one to mark it No food." : undefined}
                className="rounded-lg bg-red-600 hover:bg-red-700 text-white px-4 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50"
              >
                Reject all
              </button>
              <button
                onClick={() => setSelectedKeys(new Set())}
                className="text-xs text-muted-foreground hover:text-foreground transition-colors"
              >
                Clear
              </button>
            </>
          )}
        </div>
      )}

      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Image Feedback</h1>
          <p className="text-muted-foreground">Pre and post-meal images submitted by participants.</p>
        </div>

        {initialError ? (
          <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
            Failed to load image reviews.
          </div>
        ) : summary.length === 0 ? (
          <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-24 text-center">
            <p className="text-base font-medium">No meal images yet</p>
            <p className="mt-1 text-sm text-muted-foreground">Images submitted by participants will appear here.</p>
          </div>
        ) : (
          <div className="grid gap-4 lg:grid-cols-[19rem_minmax(0,1fr)]">
            <FeedbackParticipantRail
              participants={sortedParticipants}
              selectedId={selectedId}
              onSelect={(id) => { setSelectedId(id); setStatusFilter("all"); }}
              showCohortSwitch={isAdmin}
              cohortFilter={cohortFilter}
              onCohortChange={setCohortFilter}
              actualCount={actualParticipants.length}
              testCount={testParticipants.length}
            />

            {/* Table panel */}
            <div className="min-w-0 space-y-3">
              {selectedLoading && !selected ? (
                <div className="flex items-center justify-center rounded-xl border border-dashed py-24">
                  <p className="text-sm text-muted-foreground">Loading reviews…</p>
                </div>
              ) : selected && (
                <>
                  {/* Participant heading + controls */}
                  <div className="flex items-start justify-between gap-4 flex-wrap">
                    <div>
                      <p className="font-semibold">{selected.display_name ?? selected.participant_id}</p>
                      <p className="text-xs text-muted-foreground font-mono">{selected.participant_id}</p>
                    </div>
                    {/* Jump to pending */}
                    {counts.pending > 0 && statusFilter !== "approved" && statusFilter !== "rejected" && (
                      <button
                        onClick={jumpToFirstPending}
                        className="shrink-0 rounded-lg border bg-accent px-3 py-1.5 text-xs text-accent-foreground transition-colors hover:bg-accent/80"
                      >
                        Jump to first pending
                      </button>
                    )}
                  </div>

                  {/* Date navigator */}
                  {uniqueDates.length > 0 && currentDateStr && (
                    <div className="flex items-center justify-between rounded-xl border bg-muted/10 px-4 py-2.5">
                      <button
                        onClick={() => setDateIndex(i => Math.min(uniqueDates.length - 1, i + 1))}
                        disabled={dateIndex >= uniqueDates.length - 1}
                        className="p-1 rounded-md hover:bg-muted transition-colors disabled:opacity-30"
                      >
                        <ChevronLeft className="h-4 w-4" />
                      </button>
                      <div className="text-center">
                        <p className="text-sm font-semibold">
                          {formatIST(currentDateStr, { weekday: "short", day: "numeric", month: "long", year: "numeric" })}
                        </p>
                        <p className="text-[10px] text-muted-foreground mt-0.5">
                          {dateIndex + 1} of {uniqueDates.length} days · Wk {isoWeek(currentDateStr)}
                        </p>
                      </div>
                      <button
                        onClick={() => setDateIndex(i => Math.max(0, i - 1))}
                        disabled={dateIndex === 0}
                        className="p-1 rounded-md hover:bg-muted transition-colors disabled:opacity-30"
                      >
                        <ChevronRight className="h-4 w-4" />
                      </button>
                    </div>
                  )}

                  {/* Status filter */}
                  <div className="flex rounded-lg border overflow-hidden text-xs w-fit">
                    {(["all", "pending", "approved", "rejected"] as const).map(f => (
                      <button
                        key={f}
                        onClick={() => setStatusFilter(f)}
                        className={`px-3 py-1.5 capitalize transition-colors ${
                          statusFilter === f ? "bg-primary text-primary-foreground" : "hover:bg-muted"
                        }`}
                      >
                        {f} <span className="opacity-60">({counts[f]})</span>
                      </button>
                    ))}
                  </div>

                  {displayGroups.length === 0 ? (
                    <div className="flex items-center justify-center rounded-xl border border-dashed py-16">
                      <p className="text-sm text-muted-foreground">No records match these filters.</p>
                    </div>
                  ) : (
                    <div className="rounded-xl border overflow-hidden">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-b bg-muted/30">
                            {statusFilter === "pending" && (
                              <th className="px-4 py-2.5 w-8">
                                <IndeterminateCheckbox
                                  checked={allPageSelected}
                                  indeterminate={somePageSelected}
                                  onChange={togglePageSelect}
                                />
                              </th>
                            )}
                            <th className="text-left px-4 py-2.5 text-xs font-semibold text-muted-foreground">Meal</th>
                            <th className="text-left px-4 py-2.5 text-xs font-semibold text-muted-foreground">Status</th>
                            <th className="text-left px-4 py-2.5 text-xs font-semibold text-muted-foreground">Waiting</th>
                            <th className="text-left px-4 py-2.5 text-xs font-semibold text-muted-foreground">Reviewed by</th>
                            <th className="text-left px-4 py-2.5 text-xs font-semibold text-muted-foreground">Images</th>
                            <th className="px-4 py-2.5 w-8" />
                          </tr>
                        </thead>
                        <tbody className="divide-y">
                          {pagedGroups.map(g => {
                            const status = groupStatus(g);
                            const phone = phoneMeal(g.pre?.tracked_foods_by_ai);
                            const hasAI = !phone && !!(g.pre?.tracked_foods_by_ai || g.post?.tracked_foods_by_ai);
                            const isChecked = selectedKeys.has(g.key);
                            const waiting = daysAgo(g.date);
                            const reviewedBy = g.pre?.reviewed_by ?? g.post?.reviewed_by ?? null;
                            const reviewedByLabel = reviewedBy ? reviewedBy.split("@")[0] : null;
                            return (
                              <tr
                                key={g.key}
                                className={`transition-colors ${isChecked ? "bg-primary/5" : "hover:bg-muted/30"} cursor-pointer bg-[#fbfbfb] dark:bg-transparent`}
                              >
                                {statusFilter === "pending" && (
                                  <td className="px-4 py-3" onClick={e => e.stopPropagation()}>
                                    <input
                                      type="checkbox"
                                      checked={isChecked}
                                      onChange={() => setSelectedKeys(prev => {
                                        const next = new Set(prev);
                                        if (isChecked) next.delete(g.key); else next.add(g.key);
                                        return next;
                                      })}
                                      className="h-3.5 w-3.5 rounded border-muted-foreground/40 accent-primary cursor-pointer"
                                    />
                                  </td>
                                )}
                                <td className="px-4 py-3" onClick={() => openModal(g)}>
                                  {g.meal_slot ? (
                                    <div className="flex flex-col items-start gap-1">
                                      <MealSlotBadge slot={g.meal_slot} />
                                      <span className="text-[10px] text-muted-foreground tabular-nums">
                                        {formatIST(g.date, { hour: "2-digit", minute: "2-digit" })}
                                      </span>
                                    </div>
                                  ) : (
                                    <span className="text-xs text-muted-foreground">—</span>
                                  )}
                                </td>
                                <td className="px-4 py-3" onClick={() => openModal(g)}>
                                  <div className="flex items-center gap-1.5">
                                    <StatusBadge status={status} />
                                    {phone && <MealTicks status={phone.matchStatus} />}
                                    {hasAI && (
                                      <span title="AI analysis done" className="w-1.5 h-1.5 rounded-full bg-[#5BB9A6] shrink-0" />
                                    )}
                                  </div>
                                </td>
                                <td className="px-4 py-3" onClick={() => openModal(g)}>
                                  {status === "pending" ? (
                                    <span className="text-xs text-muted-foreground tabular-nums">{waiting}</span>
                                  ) : (
                                    <span className="text-xs text-muted-foreground">—</span>
                                  )}
                                </td>
                                <td className="px-4 py-3" onClick={() => openModal(g)}>
                                  {reviewedByLabel ? (
                                    <span className="text-xs text-foreground truncate max-w-[100px] block" title={reviewedBy ?? ""}>
                                      {reviewedByLabel}
                                    </span>
                                  ) : (
                                    <span className="text-xs text-muted-foreground">—</span>
                                  )}
                                </td>
                                <td className="px-4 py-3" onClick={() => openModal(g)}>
                                  <div className="flex items-center gap-2">
                                    <div className="flex flex-col items-center gap-0.5">
                                      <span className="text-[9px] text-muted-foreground uppercase tracking-wide">Pre</span>
                                      {g.pre?.pre_image_id ? (
                                        // eslint-disable-next-line @next/next/no-img-element
                                        <img src={resizedImageUrl(g.pre.pre_image_id, 96) ?? undefined} alt="pre" className="w-10 h-10 object-cover rounded-md border" />
                                      ) : (
                                        <div className="w-10 h-10 rounded-md border border-dashed flex items-center justify-center" title="No pre-meal image">
                                          <AlertTriangle className="h-3.5 w-3.5 text-primary" />
                                        </div>
                                      )}
                                    </div>
                                    <div className={phone ? "hidden" : "flex flex-col items-center gap-0.5"}>
                                      <span className="text-[9px] text-muted-foreground uppercase tracking-wide">Post</span>
                                      {g.post?.post_image_id ? (
                                        // eslint-disable-next-line @next/next/no-img-element
                                        <img src={resizedImageUrl(g.post.post_image_id, 96) ?? undefined} alt="post" className="w-10 h-10 object-cover rounded-md border" />
                                      ) : (
                                        <div className="w-10 h-10 rounded-md border border-dashed flex items-center justify-center" title="No post-meal image">
                                          <AlertTriangle className="h-3.5 w-3.5 text-primary" />
                                        </div>
                                      )}
                                    </div>
                                  </div>
                                </td>
                                <td className="px-4 py-3" onClick={e => e.stopPropagation()}>
                                  {confirmDeleteKey === g.key ? (
                                    <div className="flex items-center gap-1 whitespace-nowrap">
                                      <button
                                        onClick={() => deleteGroup(g)}
                                        disabled={deletingKey === g.key}
                                        className="rounded-md bg-red-500 text-white px-2 py-0.5 text-[11px] font-semibold hover:bg-red-600 disabled:opacity-50 transition-colors"
                                      >
                                        {deletingKey === g.key ? "…" : "Yes"}
                                      </button>
                                      <button
                                        onClick={() => setConfirmDeleteKey(null)}
                                        className="rounded-md border px-2 py-0.5 text-[11px] font-semibold hover:bg-muted transition-colors"
                                      >
                                        No
                                      </button>
                                    </div>
                                  ) : (
                                    <button
                                      onClick={() => setConfirmDeleteKey(g.key)}
                                      title="Delete this entry"
                                      className="p-1 rounded-md text-muted-foreground hover:text-red-500 hover:bg-red-50 dark:hover:bg-red-950/30 transition-colors"
                                    >
                                      <Trash2 className="h-3.5 w-3.5" />
                                    </button>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>

                      {totalPages > 1 && (
                        <div className="flex items-center justify-between px-4 py-3 border-t bg-muted/10">
                          <p className="text-xs text-muted-foreground">
                            {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, displayGroups.length)} of {displayGroups.length}
                          </p>
                          <div className="flex items-center gap-1">
                            <button
                              onClick={() => setPage(p => Math.max(0, p - 1))}
                              disabled={page === 0}
                              className="p-1.5 rounded-md hover:bg-muted transition-colors disabled:opacity-30"
                            >
                              <ChevronLeft className="h-4 w-4" />
                            </button>
                            <span className="text-xs px-2">Page {page + 1} of {totalPages}</span>
                            <button
                              onClick={() => setPage(p => Math.min(totalPages - 1, p + 1))}
                              disabled={page >= totalPages - 1}
                              className="p-1.5 rounded-md hover:bg-muted transition-colors disabled:opacity-30"
                            >
                              <ChevronRight className="h-4 w-4" />
                            </button>
                          </div>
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
