"use client";

import { useEffect, useState, useCallback } from "react";
import Link from "next/link";
import { Search, MessageCircle, Copy, Check, X, Plus, MoreHorizontal, Trash2, Download } from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { formatIST } from "@/lib/utils";
import { QrCode } from "@/components/qr-code";
import { PlanLogSheet } from "@/components/plan-log-sheet";
import { StatCards } from "@/components/stat-cards";
import { useMenuGaps } from "@/lib/use-menu-gaps";
import { RecruitedBy } from "@/components/recruited-by";
import { SetStatusDialog, StudyStatusPill, STUDY_STATUSES } from "@/components/participant-status";

const ACTIVATION_KEYWORD = "START ADAM";
const BOT_NUMBER = process.env.NEXT_PUBLIC_WHATSAPP_BOT_NUMBER ?? "";
const ACTIVATION_LINK = BOT_NUMBER
  ? `https://wa.me/${BOT_NUMBER}?text=${encodeURIComponent(ACTIVATION_KEYWORD)}`
  : null;

type Participant = {
  user_id: string;
  participant_id: string;
  display_name: string | null;
  onboarding_id: string | null;
  plan_status: string | null;
  plan_id: string | null;
  has_plan_rows: boolean;
  plan_status_stale: boolean;
  last_plan_at: string | null;
  created_at: string | null;
  whatsapp_phone: string | null;
  whatsapp_activated: boolean;
  is_active: boolean;
  recruited_by?: string | null;
  status?: string;
  status_note?: string | null;
  can_manage?: boolean;
};

type CreatedUser = { participant_id: string; display_name: string; user_id: string; password?: string };

const IN_PROGRESS = new Set(["generating", "optimizing", "saving"]);
type CohortFilter = "actual" | "test";

function isInProgressStatus(status: string | null): boolean {
  if (!status) return false;
  return IN_PROGRESS.has(status) || status.startsWith("optimizing ");
}

// plan_status_stale (from the backend) means a real success happened more
// recently than whatever set this error -- e.g. a stray/duplicate retry that
// failed AFTER the participant's latest week already completed for real.
function isFailedStatus(status: string | null, stale?: boolean): boolean {
  if (stale) return false;
  // "No solution" matches the old generic fallback message; "No feasible"
  // matches services/lp_optimizer.py's actual message on a genuinely
  // Infeasible/empty solve ("No feasible weekly menu found...") -- confirmed
  // missing for real on A003_ANISH: that exact status never matched either
  // check, so hasFailed stayed false and no Retry button ever appeared.
  return Boolean(
    status?.startsWith("error") || status?.includes("No solution") || status?.includes("No feasible")
  );
}

function hasUsablePlan(participant: Participant): boolean {
  return Boolean(participant.plan_status?.startsWith("ok:") || participant.has_plan_rows);
}

function isTestUser(participant: Participant) {
  return participant.participant_id?.toUpperCase().startsWith("P");
}

function isActualUser(participant: Participant) {
  return !isTestUser(participant);
}

function StatusBadge({ participant }: { participant: Participant }) {
  const status = participant.plan_status;
  if (participant.has_plan_rows && isFailedStatus(status, participant.plan_status_stale))
    return <span className="pill pill-ok">Ready</span>;
  if (!status) return <span className="pill pill-none">No plan</span>;
  if (status.startsWith("ok:")) return <span className="pill pill-ok">Ready</span>;
  if (isInProgressStatus(status))
    return (
      <span className="pill pill-gen">
        <span className="h-1.5 w-1.5 rounded-full border border-current border-t-transparent animate-spin" />
        Generating
      </span>
    );
  if (isFailedStatus(status, participant.plan_status_stale))
    return <span className="pill pill-bad">Failed</span>;
  return <span className="text-[13px] text-muted-foreground">{status}</span>;
}

export type UsersPageParticipant = Participant;

function WhatsAppStatus({ participant }: { participant: Participant }) {
  if (!participant.whatsapp_phone) {
    return <span className="text-muted-foreground">Not linked</span>;
  }

  return (
    <span
      title={participant.whatsapp_activated ? "Activated" : `Linked, awaiting "${ACTIVATION_KEYWORD}"`}
      className={`pill ${participant.whatsapp_activated ? "pill-ok" : "pill-mut"}`}
    >
      <MessageCircle className="h-3.5 w-3.5" />
      {participant.whatsapp_activated ? "Active" : "Linked"}
    </span>
  );
}

function fmtDate(iso: string | null, opts?: Intl.DateTimeFormatOptions) {
  if (!iso) return "—";
  return formatIST(iso, opts ?? { day: "numeric", month: "short", year: "numeric" });
}

export function UsersClient({
  initialParticipants,
  initialIsAdmin,
  initialError = null,
}: {
  initialParticipants: Participant[];
  initialIsAdmin: boolean;
  initialError?: string | null;
}) {
  const [participants, setParticipants] = useState<Participant[]>(initialParticipants);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(initialError);
  const [search, setSearch] = useState("");
  const [cohortFilter, setCohortFilter] = useState<CohortFilter>("actual");
  const [statusFilter, setStatusFilter] = useState<"all" | "ready" | "generating" | "none" | "failed">("all");
  const [showDisabled, setShowDisabled] = useState(false);
  const [showModal, setShowModal] = useState(false);
  const [displayName, setDisplayName] = useState("");
  const [group, setGroup] = useState<"test" | "participant">("test");
  const [submitting, setSubmitting] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreatedUser | null>(null);
  const [isAdmin] = useState(initialIsAdmin);
  const [linkingUser, setLinkingUser] = useState<Participant | null>(null);
  const [logParticipant, setLogParticipant] = useState<Participant | null>(null);
  const [waPhone, setWaPhone] = useState("");
  const [waSubmitting, setWaSubmitting] = useState(false);
  const [waError, setWaError] = useState<string | null>(null);
  const [waJustLinked, setWaJustLinked] = useState(false);
  const { noMenu, noGl } = useMenuGaps(participants);
  const [studyFilter, setStudyFilter] = useState<string>("all");
  const [recruiter, setRecruiter] = useState<string>("all");
  const [statusParticipant, setStatusParticipant] = useState<Participant | null>(null);
  const [copiedFor, setCopiedFor] = useState<string | null>(null);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);
  const [confirmParticipant, setConfirmParticipant] = useState<Participant | null>(null);
  const [deleteParticipant, setDeleteParticipant] = useState<Participant | null>(null);
  const [deleteConfirmText, setDeleteConfirmText] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deletedBackup, setDeletedBackup] = useState<{ label: string; url: string | null } | null>(null);

  function copyActivationLink(key: string) {
    if (!ACTIVATION_LINK) return;
    navigator.clipboard.writeText(ACTIVATION_LINK).then(() => {
      setCopiedFor(key);
      setTimeout(() => setCopiedFor((k) => (k === key ? null : k)), 2000);
    });
  }

  const load = useCallback(async () => {
    const res = await fetch("/api/users");
    if (!res.ok) { setError("Failed to load participants"); setLoading(false); return; }
    const data: Participant[] = await res.json();
    setParticipants(isAdmin ? data : data.filter((p) => p.participant_id?.toUpperCase().startsWith("A")));
    setLoading(false);
  }, [isAdmin]);

  // Poll while any plan is generating
  useEffect(() => {
    const hasInProgress = participants.some((p) => isInProgressStatus(p.plan_status));
    if (!hasInProgress) return;
    const id = setInterval(load, 8000);
    return () => clearInterval(id);
  }, [participants, load]);

  async function handleAddUser(e: React.FormEvent) {
    e.preventDefault();
    if (!displayName.trim()) return;
    setSubmitting(true);
    setAddError(null);
    const res = await fetch("/api/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: displayName.trim(), group: isAdmin ? group : "participant" }),
    });
    const data = await res.json();
    if (!res.ok) { setAddError(data.detail ?? "Failed to create participant"); setSubmitting(false); return; }
    setCreated(data);
    setSubmitting(false);
    load();
  }

  async function handleLinkWhatsapp(e: React.FormEvent) {
    e.preventDefault();
    if (!linkingUser || !waPhone.trim()) return;
    setWaSubmitting(true);
    setWaError(null);
    const res = await fetch("/api/whatsapp/link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: linkingUser.user_id, phone: waPhone.trim() }),
    });
    const data = await res.json();
    if (!res.ok) { setWaError(data.detail ?? "Failed to link WhatsApp"); setWaSubmitting(false); return; }
    setWaSubmitting(false);
    setWaJustLinked(true);
    load();
  }

  async function handleUnlinkWhatsapp(userId: string, phone: string) {
    if (!window.confirm(`Unlink WhatsApp number ${phone}? This can't be undone — the participant would need to be re-linked and reactivated.`)) {
      return;
    }
    await fetch(`/api/whatsapp/link/${encodeURIComponent(userId)}`, {
      method: "DELETE",
    });
    load();
  }

  async function retryPlan(participant: Participant) {
    if (!participant.onboarding_id) {
      setError("Cannot retry: missing onboarding session for participant");
      return;
    }
    setRetryingId(participant.user_id);
    setError(null);
    try {
      const res = await fetch("/api/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          onboarding_id: participant.onboarding_id,
          target_user_id: participant.user_id,
        }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail ?? "Failed to queue retry");
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to queue retry");
    } finally {
      setRetryingId(null);
    }
  }

  async function confirmToggleActive() {
    if (!confirmParticipant) return;
    const participant = confirmParticipant;
    const nextActive = !participant.is_active;
    const verb = nextActive ? "re-enable" : "disable";
    setTogglingId(participant.user_id);
    try {
      const res = await fetch(`/api/users/${encodeURIComponent(participant.user_id)}/active`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: nextActive }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail ?? `Failed to ${verb} participant`);
      }
      await load();
      setConfirmParticipant(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to ${verb} participant`);
    } finally {
      setTogglingId(null);
    }
  }

  async function confirmDelete() {
    if (!deleteParticipant) return;
    const participant = deleteParticipant;
    setDeletingId(participant.user_id);
    try {
      const res = await fetch(`/api/users/${encodeURIComponent(participant.user_id)}`, { method: "DELETE" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail ?? "Failed to delete participant");
      }
      setDeleteParticipant(null);
      setDeleteConfirmText("");
      setDeletedBackup({
        label: participant.display_name ?? participant.participant_id,
        url: typeof data.backup_url === "string" ? data.backup_url : null,
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete participant");
    } finally {
      setDeletingId(null);
    }
  }

  function closeDeleteModal() {
    if (deletingId !== null) return;
    setDeleteParticipant(null);
    setDeleteConfirmText("");
  }

  function closeWaModal() {
    setLinkingUser(null);
    setWaPhone("");
    setWaError(null);
    setWaJustLinked(false);
  }

  function openAddModal() {
    setGroup(isAdmin && cohortFilter === "test" ? "test" : "participant");
    setShowModal(true);
  }

  function closeModal() {
    setShowModal(false);
    setDisplayName("");
    setGroup(isAdmin ? "test" : "participant");
    setAddError(null);
    setCreated(null);
  }

  const actualUsers = participants.filter(isActualUser);
  const testUsers = participants.filter(isTestUser);
  const showCohortSwitch = isAdmin;
  const cohortParticipants = showCohortSwitch && cohortFilter === "test" ? testUsers : actualUsers;
  const disabledCount = cohortParticipants.filter((p) => !p.is_active).length;
  // Disabled participants are excluded from every count/list on this page by
  // default (not just the table) -- showDisabled opts back in everywhere at once.
  const enabledParticipants = showDisabled ? cohortParticipants : cohortParticipants.filter((p) => p.is_active);
  // Who recruited how many, and where each of them stands in the study. Each
  // list of counts follows the other filter, so the two add up.
  const byRecruiter = (p: Participant) => recruiter === "all" || (p.recruited_by ?? "") === recruiter;
  const byStudy = (p: Participant) => studyFilter === "all" || (p.status ?? "active") === studyFilter;
  const recruiterCounts = new Map<string, number>();
  for (const p of enabledParticipants.filter(byStudy)) {
    if (p.recruited_by) recruiterCounts.set(p.recruited_by, (recruiterCounts.get(p.recruited_by) ?? 0) + 1);
  }
  if (recruiter !== "all" && !recruiterCounts.has(recruiter)) recruiterCounts.set(recruiter, 0);
  const studyPool = enabledParticipants.filter(byRecruiter);
  const visibleParticipants = studyPool.filter(byStudy);
  const total = visibleParticipants.length;
  const ready = visibleParticipants.filter(hasUsablePlan).length;
  const generating = visibleParticipants.filter((p) => isInProgressStatus(p.plan_status)).length;
  const noPlan = visibleParticipants.filter((p) => !p.plan_status && !p.has_plan_rows).length;

  const failed = visibleParticipants.filter((p) => isFailedStatus(p.plan_status, p.plan_status_stale)).length;

  const filtered = visibleParticipants.filter((p) => {
    const q = search.trim().toLowerCase();
    if (q && !p.participant_id.toLowerCase().includes(q) && !(p.display_name ?? "").toLowerCase().includes(q)) return false;
    if (statusFilter === "ready" && !hasUsablePlan(p)) return false;
    if (statusFilter === "generating" && !isInProgressStatus(p.plan_status)) return false;
    if (statusFilter === "none" && (p.plan_status || p.has_plan_rows)) return false;
    if (statusFilter === "failed" && !isFailedStatus(p.plan_status, p.plan_status_stale)) return false;
    return true;
  });

  return (
    <div className="page">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="page-title">Participants</h1>
          <p className="page-sub">Track onboarding, plan readiness, and follow-up signals.</p>
        </div>
        <button
          onClick={openAddModal}
          className="btn btn-solid btn-lg"
        >
          <Plus className="h-4 w-4" />
          Add Participant
        </button>
      </div>

      {/* Stat cards — shown once data is loaded */}
      {!loading && !error && total > 0 && (
        <StatCards total={total} ready={ready} generating={generating} noPlan={noPlan} failed={failed} />
      )}

      {/* Table */}
      {loading ? (
        <div className="overflow-hidden rounded-3xl border bg-card/75">
          <div className="h-10 bg-muted/50 border-b" />
          {[1, 2, 3].map((i) => <div key={i} className="h-14 border-b bg-muted/20 animate-pulse" />)}
        </div>
      ) : error ? (
        <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">{error}</div>
      ) : participants.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-3xl border border-dashed bg-card/70 py-24 text-center">
          <p className="text-base font-medium">No participants yet</p>
          <p className="mt-1 text-sm text-muted-foreground">Add your first participant to get started.</p>
          <button
            onClick={openAddModal}
            className="mt-4 rounded-2xl bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
          >
            Add Participant
          </button>
        </div>
      ) : cohortParticipants.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-3xl border border-dashed bg-card/70 py-24 text-center">
          <p className="text-base font-medium">
            No {cohortFilter === "test" ? "test users" : "actual users"} yet
          </p>
          <p className="mt-1 text-sm text-muted-foreground">
            {cohortFilter === "test"
              ? "Create a test user from Add Participant to keep trial runs separate."
              : "Create an actual participant to begin onboarding."}
          </p>
          <button
            onClick={openAddModal}
            className="mt-4 rounded-2xl bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
          >
            Add {cohortFilter === "test" ? "Test User" : "Participant"}
          </button>
        </div>
      ) : (
        <div className="panel flex-1">
          <div className="flex flex-col gap-3 border-b p-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
              {showCohortSwitch && (
                <div className="inline-flex w-fit rounded-xl border bg-background/60 p-1">
                  {[
                    { key: "actual" as const, label: "Actual", count: actualUsers.length },
                    { key: "test" as const, label: "Test", count: testUsers.length },
                  ].map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => setCohortFilter(item.key)}
                      className={`rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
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
              <div className="relative min-w-64 flex-1 sm:w-[380px] sm:flex-none">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search participants"
                  className="h-10 w-full rounded-xl border border-[#bcd6c8] bg-white pl-9 pr-3 text-sm dark:border-border dark:bg-background focus:outline-none focus:ring-2 focus:ring-primary/30"
                />
              </div>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(["all", "ready", "generating", "none", "failed"] as const).map((f) => (
                <button
                  key={f}
                  onClick={() => setStatusFilter(f)}
                  className={`chip ${statusFilter === f ? "chip-on" : ""}`}
                >
                  {f === "all" ? "All" : f === "ready" ? "Ready" : f === "generating" ? "Generating" : f === "none" ? "No plan" : "Failed"}
                </button>
              ))}
              {disabledCount > 0 && (
                <button
                  type="button"
                  onClick={() => setShowDisabled((v) => !v)}
                  className={`chip ${showDisabled ? "chip-on" : ""}`}
                >
                  {showDisabled ? "Hide disabled" : `Show disabled (${disabledCount})`}
                </button>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b px-3 py-2.5">
            <div className="flex flex-wrap gap-1.5">
              {[{ key: "all", label: "Everyone" }, ...STUDY_STATUSES].map((s) => (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => setStudyFilter(s.key)}
                  className={`chip ${studyFilter === s.key ? "chip-on" : ""}`}
                >
                  {s.label}
                  <span className="ml-2 opacity-75">
                    {s.key === "all" ? studyPool.length : studyPool.filter((p) => (p.status ?? "active") === s.key).length}
                  </span>
                </button>
              ))}
            </div>
            <label className="flex items-center gap-2 text-sm font-medium text-muted-foreground lg:ml-auto">
              Recruited by
              <select
                value={recruiter}
                onChange={(e) => setRecruiter(e.target.value)}
                className="h-10 rounded-xl border bg-card px-3 text-sm font-medium text-foreground"
              >
                <option value="all">All staff</option>
                {[...recruiterCounts].sort((a, b) => b[1] - a[1]).map(([name, count]) => (
                  <option key={name} value={name}>{name} ({count})</option>
                ))}
              </select>
            </label>
          </div>
          <div className="flex-1 overflow-x-auto">
            <table className="data-table min-w-[1100px]">
              <thead>
                <tr>
                  <th className="w-[10%]">Participant</th>
                  <th className="w-[18%]">Name</th>
                  <th className="w-[18%]">Plan Status</th>
                  <th className="w-[12%]">WhatsApp</th>
                  <th className="w-[11%]">Last Updated</th>
                  <th className="w-[11%]">Recruited</th>
                  <th />
                </tr>
              </thead>
              <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-sm text-muted-foreground">
                    No participants match your search.
                  </td>
                </tr>
              ) : null}
              {filtered.map((p) => {
                const inProgress = isInProgressStatus(p.plan_status);
                const hasReady = hasUsablePlan(p);
                const hasFailed = isFailedStatus(p.plan_status, p.plan_status_stale);
                const mine = p.can_manage !== false;
                const inStudy = (p.status ?? "active") === "active";
                return (
                  <tr key={p.user_id}>
                    <td className="id">{p.participant_id}</td>
                    <td className="name">
                      {p.display_name ?? "—"}
                      {!p.is_active && (
                        <span className="ml-2 rounded-md bg-destructive/10 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-destructive">
                          Disabled
                        </span>
                      )}
                      <StudyStatusPill status={p.status} note={p.status_note} showActive className="ml-2" />
                      <RecruitedBy name={p.recruited_by} className="ml-2" />
                    </td>
                    <td>
                      <span className="flex flex-wrap gap-2">
                        <StatusBadge participant={p} />
                        {noMenu.has(p.user_id) && !inProgress && <span className="pill pill-bad">No menu today</span>}
                        {noGl.has(p.user_id) && !inProgress && <span className="pill pill-warn">No GL</span>}
                      </span>
                    </td>
                    <td><WhatsAppStatus participant={p} /></td>
                    <td className="whitespace-nowrap text-muted-foreground">{fmtDate(p.last_plan_at)}</td>
                    <td className="whitespace-nowrap text-muted-foreground">{fmtDate(p.created_at)}</td>
                    <td>
                      <div className="flex items-center justify-end gap-3">
                        {(hasReady || inProgress) && (
                          <Link href={`/dashboard/preferences?user=${encodeURIComponent(p.user_id)}`} className="text-link">
                            Preferences
                          </Link>
                        )}
                        {hasReady ? (
                          <Link
                            href={`/dashboard/recommendations?user=${encodeURIComponent(p.user_id)}`}
                            className="btn btn-solid w-[104px]"
                          >
                            View Plan
                          </Link>
                        ) : null}
                        {hasFailed && mine && inStudy ? (
                          <button
                            type="button"
                            onClick={() => retryPlan(p)}
                            disabled={retryingId === p.user_id}
                            className="btn btn-line w-[104px]"
                            title={hasReady ? "Retry next missing week" : undefined}
                          >
                            {retryingId === p.user_id ? "Retrying..." : "Retry"}
                          </button>
                        ) : !hasReady && !p.plan_status && mine && inStudy ? (
                          <Link
                            href={`/onboarding?participant_id=${encodeURIComponent(p.user_id)}`}
                            className="btn btn-line w-[104px]"
                          >
                            Onboard
                          </Link>
                        ) : inProgress ? (
                          <button
                            type="button"
                            onClick={() => setLogParticipant(p)}
                            className="btn btn-line w-[104px]"
                          >
                            Show logs
                          </button>
                        ) : null}
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <button
                              type="button"
                              className="btn btn-line w-9 px-0"
                              aria-label={`More actions for ${p.display_name ?? p.participant_id}`}
                            >
                              <MoreHorizontal className="h-4 w-4" />
                            </button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end" className="w-44">
                            {(hasReady || inProgress) && (
                              <DropdownMenuItem asChild>
                                <Link href={`/dashboard/preferences?user=${encodeURIComponent(p.user_id)}`}>
                                  Preferences
                                </Link>
                              </DropdownMenuItem>
                            )}
                            {p.plan_status && !inProgress && (
                              // Opened after the menu has closed, or the two fight over focus.
                              <DropdownMenuItem onSelect={() => setTimeout(() => setLogParticipant(p), 0)}>
                                Plan logs
                              </DropdownMenuItem>
                            )}
                            {mine && !p.whatsapp_phone && (
                              <DropdownMenuItem onSelect={() => setLinkingUser(p)}>
                                <MessageCircle className="h-4 w-4" />
                                Link WhatsApp
                              </DropdownMenuItem>
                            )}
                            {p.whatsapp_phone && !p.whatsapp_activated && ACTIVATION_LINK && (
                              <DropdownMenuItem onSelect={() => copyActivationLink(p.user_id)}>
                                {copiedFor === p.user_id ? (
                                  <Check className="h-4 w-4" />
                                ) : (
                                  <Copy className="h-4 w-4" />
                                )}
                                {copiedFor === p.user_id ? "Copied" : "Copy activation"}
                              </DropdownMenuItem>
                            )}
                            {mine && p.whatsapp_phone && (
                              <DropdownMenuItem
                                variant="destructive"
                                onSelect={() => handleUnlinkWhatsapp(p.user_id, p.whatsapp_phone!)}
                              >
                                <X className="h-4 w-4" />
                                Unlink WhatsApp
                              </DropdownMenuItem>
                            )}
                            {mine ? (
                              <>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem onSelect={() => setTimeout(() => setStatusParticipant(p), 0)}>
                              Set status
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              variant={p.is_active ? "destructive" : "default"}
                              disabled={togglingId === p.user_id}
                              onSelect={() => setConfirmParticipant(p)}
                            >
                              {p.is_active ? <X className="h-4 w-4" /> : <Check className="h-4 w-4" />}
                              {togglingId === p.user_id ? "Updating..." : p.is_active ? "Disable participant" : "Re-enable participant"}
                            </DropdownMenuItem>
                            {!p.is_active && (
                              <DropdownMenuItem
                                variant="destructive"
                                disabled={deletingId === p.user_id}
                                onSelect={() => setDeleteParticipant(p)}
                              >
                                <Trash2 className="h-4 w-4" />
                                {deletingId === p.user_id ? "Deleting..." : "Delete permanently"}
                              </DropdownMenuItem>
                            )}
                              </>
                            ) : (
                              <p className="px-2 py-1.5 text-xs text-muted-foreground">Only {p.recruited_by ?? "the recruiter"} or an admin can change this participant.</p>
                            )}
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    </td>
                  </tr>
                );
              })}
              </tbody>
            </table>
          </div>
          <div className="panel-foot">
            {filtered.length !== total ? `${filtered.length} of ${total}` : total} {cohortFilter === "test" ? "test user" : "actual user"}{total !== 1 ? "s" : ""}
          </div>
        </div>
      )}

      <PlanLogSheet participant={logParticipant} onClose={() => setLogParticipant(null)} />

      {statusParticipant && (
        <SetStatusDialog
          userId={statusParticipant.user_id}
          name={statusParticipant.display_name ?? statusParticipant.participant_id}
          status={statusParticipant.status ?? "active"}
          note={statusParticipant.status_note ?? ""}
          onClose={() => setStatusParticipant(null)}
          onSaved={() => { setStatusParticipant(null); load(); }}
        />
      )}

      {/* Add participant modal */}
      {showModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm"
          onClick={(e) => { if (e.target === e.currentTarget) closeModal(); }}
        >
          <div className="relative w-full max-w-sm rounded-xl border bg-background p-6 shadow-lg space-y-5">
            <button
              onClick={closeModal}
              className="absolute top-3 right-3 rounded-md p-1 text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
              aria-label="Close"
            >
              ✕
            </button>
            {created ? (
              <>
                <div className="space-y-0.5">
                  <p className="text-base font-semibold">Participant created</p>
                  <p className="text-xs text-muted-foreground">Share these login details with the participant.</p>
                </div>
                <div className="rounded-xl border bg-muted/30 p-4 space-y-2 text-sm">
                  {[
                    { label: "Participant ID", value: <span className="font-mono font-semibold">{created.participant_id}</span> },
                    { label: "Name", value: created.display_name },
                    { label: "Password", value: <span className="font-mono font-semibold">{created.password ?? "—"}</span> },
                  ].map(({ label, value }) => (
                    <div key={label} className="flex justify-between items-center gap-4">
                      <span className="text-muted-foreground shrink-0">{label}</span>
                      <span className="text-right">{value}</span>
                    </div>
                  ))}
                </div>
                <div className="flex gap-2">
                  <Link
                    href={`/onboarding?participant_id=${encodeURIComponent(created.user_id)}`}
                    className="flex-1 rounded-lg bg-primary px-3 py-2 text-xs font-medium text-primary-foreground hover:bg-primary/90 transition-colors text-center"
                  >
                    Start Onboarding →
                  </Link>
                  <button onClick={closeModal} className="rounded-lg border px-3 py-2 text-xs font-medium hover:bg-muted transition-colors">
                    Done
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="space-y-0.5">
                  <p className="text-base font-semibold">Add Participant</p>
                  <p className="text-xs text-muted-foreground">Create a participant account for your study.</p>
                </div>
                <form onSubmit={handleAddUser} className="space-y-3">
                  {isAdmin && (
                    <div className="space-y-1">
                      <label className="text-xs font-medium">Group</label>
                      <select
                        value={group}
                        onChange={(e) => setGroup(e.target.value as "test" | "participant")}
                        className="w-full rounded-lg border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40"
                      >
                        <option value="test">Test user (P001, P002…)</option>
                        <option value="participant">Participant (A001, A002…)</option>
                      </select>
                    </div>
                  )}
                  <div className="space-y-1">
                    <label className="text-xs font-medium">Full Name</label>
                    <input
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="e.g. Anjali Sharma"
                      required
                      autoFocus
                      className="w-full rounded-lg border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40"
                    />
                  </div>
                  {addError && (
                    <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">{addError}</p>
                  )}
                  <div className="flex gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={submitting || !displayName.trim()}
                      className="flex-1 rounded-lg bg-primary px-3 py-2 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50 transition-colors"
                    >
                      {submitting ? "Creating…" : "Create Participant"}
                    </button>
                    <button type="button" onClick={closeModal} className="rounded-lg border px-3 py-2 text-xs font-medium hover:bg-muted transition-colors">
                      Cancel
                    </button>
                  </div>
                </form>
              </>
            )}
          </div>
        </div>
      )}

      {/* Link WhatsApp modal */}
      {linkingUser && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm"
          onClick={(e) => { if (e.target === e.currentTarget) closeWaModal(); }}
        >
          <div className="relative w-full max-w-sm rounded-xl border bg-background p-6 shadow-lg space-y-5">
            <button
              onClick={closeWaModal}
              className="absolute top-3 right-3 rounded-md p-1 text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
              aria-label="Close"
            >
              ✕
            </button>
            {waJustLinked ? (
              <>
                <div className="space-y-0.5">
                  <p className="text-base font-semibold">Number linked</p>
                  <p className="text-xs text-muted-foreground">
                    Send {linkingUser.display_name ?? linkingUser.participant_id} this link — one tap opens
                    WhatsApp with <span className="font-mono">{ACTIVATION_KEYWORD}</span> pre-filled, they just
                    tap Send to activate.
                  </p>
                </div>
                {ACTIVATION_LINK ? (
                  <div className="flex flex-col items-center gap-3 rounded-xl border bg-muted/30 p-4">
                    <QrCode value={ACTIVATION_LINK} size={160} />
                    <p className="text-xs text-muted-foreground text-center">
                      If the participant is with you now, have them scan this with their own phone.
                    </p>
                    <div className="flex items-center gap-2 w-full">
                      <span className="flex-1 truncate text-xs font-mono">{ACTIVATION_LINK}</span>
                      <button
                        onClick={() => copyActivationLink("modal")}
                        className="shrink-0 inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium hover:bg-muted transition-colors"
                      >
                        {copiedFor === "modal" ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                        {copiedFor === "modal" ? "Copied" : "Copy"}
                      </button>
                    </div>
                  </div>
                ) : (
                  <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                    NEXT_PUBLIC_WHATSAPP_BOT_NUMBER isn&apos;t configured — can&apos;t build the activation link.
                    Coordinator can still ask the participant to text {ACTIVATION_KEYWORD} manually.
                  </p>
                )}
                <button onClick={closeWaModal} className="w-full rounded-lg border px-3 py-2 text-xs font-medium hover:bg-muted transition-colors">
                  Done
                </button>
              </>
            ) : (
              <>
                <div className="space-y-0.5">
                  <p className="text-base font-semibold">Link WhatsApp</p>
                  <p className="text-xs text-muted-foreground">
                    {linkingUser.display_name ?? linkingUser.participant_id} will need to send
                    <span className="font-mono"> {ACTIVATION_KEYWORD} </span>
                    to activate reminders on this number.
                  </p>
                </div>
                <form onSubmit={handleLinkWhatsapp} className="space-y-3">
                  <div className="space-y-1">
                    <label className="text-xs font-medium">Phone number</label>
                    <input
                      value={waPhone}
                      onChange={(e) => setWaPhone(e.target.value)}
                      placeholder="919876543210"
                      required
                      autoFocus
                      className="w-full rounded-lg border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40"
                    />
                    <p className="text-xs text-muted-foreground">Country code + number, digits only — no spaces or +.</p>
                  </div>
                  {waError && (
                    <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">{waError}</p>
                  )}
                  <div className="flex gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={waSubmitting || !waPhone.trim()}
                      className="flex-1 rounded-lg bg-primary px-3 py-2 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50 transition-colors"
                    >
                      {waSubmitting ? "Linking…" : "Link"}
                    </button>
                    <button type="button" onClick={closeWaModal} className="rounded-lg border px-3 py-2 text-xs font-medium hover:bg-muted transition-colors">
                      Cancel
                    </button>
                  </div>
                </form>
              </>
            )}
          </div>
        </div>
      )}
      {confirmParticipant && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm"
          onClick={(e) => { if (e.target === e.currentTarget && togglingId === null) setConfirmParticipant(null); }}
        >
          <div className="relative w-full max-w-sm rounded-xl border bg-background p-6 shadow-lg space-y-4">
            <button
              onClick={() => setConfirmParticipant(null)}
              disabled={togglingId !== null}
              className="absolute top-3 right-3 rounded-md p-1 text-muted-foreground hover:text-foreground hover:bg-muted transition-colors disabled:opacity-50"
              aria-label="Close"
            >
              ✕
            </button>
            <div className="space-y-1.5">
              <p className="text-base font-semibold">
                {confirmParticipant.is_active ? "Disable" : "Re-enable"} {confirmParticipant.display_name ?? confirmParticipant.participant_id}?
              </p>
              <p className="text-xs text-muted-foreground">
                {confirmParticipant.is_active
                  ? "They'll stop receiving any notifications (push, WhatsApp) and no new plan generation will run for them. An in-progress generation, if any, is left to finish."
                  : "Plan generation and notifications (push, WhatsApp) will resume for this participant."}
              </p>
            </div>
            <div className="flex gap-2 pt-1">
              <button
                type="button"
                onClick={confirmToggleActive}
                disabled={togglingId !== null}
                className={`flex-1 rounded-lg px-3 py-2 text-xs font-medium transition-colors disabled:opacity-50 ${
                  confirmParticipant.is_active
                    ? "bg-destructive text-white hover:bg-destructive/90"
                    : "bg-primary text-primary-foreground hover:bg-primary/90"
                }`}
              >
                {togglingId !== null ? "Updating…" : confirmParticipant.is_active ? "Disable" : "Re-enable"}
              </button>
              <button
                type="button"
                onClick={() => setConfirmParticipant(null)}
                disabled={togglingId !== null}
                className="rounded-lg border px-3 py-2 text-xs font-medium hover:bg-muted transition-colors disabled:opacity-50"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
      {deleteParticipant && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm"
          onClick={(e) => { if (e.target === e.currentTarget) closeDeleteModal(); }}
        >
          <div className="relative w-full max-w-sm rounded-xl border bg-background p-6 shadow-lg space-y-4">
            <button
              onClick={closeDeleteModal}
              disabled={deletingId !== null}
              className="absolute top-3 right-3 rounded-md p-1 text-muted-foreground hover:text-foreground hover:bg-muted transition-colors disabled:opacity-50"
              aria-label="Close"
            >
              ✕
            </button>
            <div className="space-y-1.5">
              <p className="text-base font-semibold text-destructive">
                Permanently delete {deleteParticipant.display_name ?? deleteParticipant.participant_id}?
              </p>
              <p className="text-xs text-muted-foreground">
                This removes every row of their data — plan, diet logs, weight, activity, WhatsApp link — and
                their login, for good. This can&apos;t be undone.
              </p>
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium">
                Type <span className="font-mono font-semibold">{deleteParticipant.participant_id}</span> to confirm
              </label>
              <input
                value={deleteConfirmText}
                onChange={(e) => setDeleteConfirmText(e.target.value)}
                autoFocus
                disabled={deletingId !== null}
                className="w-full rounded-lg border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-destructive/40 disabled:opacity-50"
              />
            </div>
            <div className="flex gap-2 pt-1">
              <button
                type="button"
                onClick={confirmDelete}
                disabled={deletingId !== null || deleteConfirmText.trim() !== deleteParticipant.participant_id}
                className="flex-1 rounded-lg bg-destructive px-3 py-2 text-xs font-medium text-white hover:bg-destructive/90 disabled:opacity-50 transition-colors"
              >
                {deletingId !== null ? "Deleting…" : "Delete permanently"}
              </button>
              <button
                type="button"
                onClick={closeDeleteModal}
                disabled={deletingId !== null}
                className="rounded-lg border px-3 py-2 text-xs font-medium hover:bg-muted transition-colors disabled:opacity-50"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
      {deletedBackup && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm"
          onClick={(e) => { if (e.target === e.currentTarget) setDeletedBackup(null); }}
        >
          <div className="relative w-full max-w-sm rounded-xl border bg-background p-6 shadow-lg space-y-4">
            <button
              onClick={() => setDeletedBackup(null)}
              className="absolute top-3 right-3 rounded-md p-1 text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
              aria-label="Close"
            >
              ✕
            </button>
            <div className="space-y-1.5">
              <p className="text-base font-semibold">{deletedBackup.label} deleted</p>
              <p className="text-xs text-muted-foreground">
                {deletedBackup.url
                  ? "A backup of everything that was deleted was saved. The link below expires in 30 days — download it now if you want to keep a copy."
                  : "Deleted, but no backup download link came back — check the backend logs if that's unexpected."}
              </p>
            </div>
            {deletedBackup.url && (
              <a
                href={deletedBackup.url}
                target="_blank"
                rel="noopener noreferrer"
                download
                className="flex items-center justify-center gap-2 rounded-lg bg-primary px-3 py-2 text-xs font-medium text-primary-foreground hover:bg-primary/90 transition-colors"
              >
                <Download className="h-3.5 w-3.5" />
                Download backup
              </a>
            )}
            <button
              type="button"
              onClick={() => setDeletedBackup(null)}
              className="w-full rounded-lg border px-3 py-2 text-xs font-medium hover:bg-muted transition-colors"
            >
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
