"use client";

import { useEffect, useState, useCallback } from "react";
import Link from "next/link";
import { AlertCircle } from "lucide-react";
import { formatIST } from "@/lib/utils";
import { StatCards } from "@/components/stat-cards";
import { useMenuGaps } from "@/lib/use-menu-gaps";
import { RecruitedBy } from "@/components/recruited-by";
import { StudyStatusPill } from "@/components/participant-status";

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
  recruited_by?: string | null;
  status?: string;
  can_manage?: boolean;
};

const IN_PROGRESS = new Set(["generating", "optimizing", "saving"]);

export type MealPlanParticipant = Participant;

function isInProgressStatus(status: string | null): boolean {
  if (!status) return false;
  return IN_PROGRESS.has(status) || status.startsWith("optimizing ");
}

// plan_status_stale (from the backend) means a real success happened more
// recently than whatever set this error -- e.g. a stray/duplicate retry that
// failed AFTER the participant's latest week already completed for real.
// Treating that as "failed" would show a Retry button implying something's
// still broken when it isn't; has_plan_rows alone can't tell these apart
// (a genuinely-still-stuck participant, like one needing next week generated,
// usually also has old rows from an earlier successful week).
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

function statusLabel(participant: Participant): { label: string; className: string } {
  const status = participant.plan_status;
  if (participant.has_plan_rows && isFailedStatus(status, participant.plan_status_stale)) {
    return { label: "Ready", className: "pill-ok" };
  }
  if (!status) return { label: "No plan", className: "pill-none" };
  if (status.startsWith("ok:")) return { label: "Ready", className: "pill-ok" };
  if (isInProgressStatus(status)) return { label: "Generating", className: "pill-gen" };
  if (isFailedStatus(status, participant.plan_status_stale)) return { label: "Failed", className: "pill-bad" };
  return { label: status, className: "pill-none" };
}

function fmtDate(iso: string | null) {
  if (!iso) return "—";
  return formatIST(iso, {
    day: "numeric", month: "short", year: "numeric",
  });
}

export function MealPlansClient({
  initialParticipants,
  initialError = null,
}: {
  initialParticipants: Participant[];
  initialError?: string | null;
}) {
  const [participants, setParticipants] = useState<Participant[]>(initialParticipants);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(initialError);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const { noMenu, noGl } = useMenuGaps(participants);

  const load = useCallback(async () => {
    const res = await fetch("/api/users");
    if (!res.ok) { setError("Failed to load participants"); setLoading(false); return; }
    setParticipants(await res.json());
    setLoading(false);
  }, []);

  useEffect(() => {
    const hasInProgress = participants.some((p) => isInProgressStatus(p.plan_status));
    if (!hasInProgress) return;
    const id = setInterval(load, 8000);
    return () => clearInterval(id);
  }, [participants, load]);

  const total = participants.length;
  const ready = participants.filter(hasUsablePlan).length;
  const generating = participants.filter((p) => isInProgressStatus(p.plan_status)).length;
  const noPlan = participants.filter((p) => !p.plan_status && !p.has_plan_rows).length;

  const failed = participants.filter((p) => isFailedStatus(p.plan_status, p.plan_status_stale)).length;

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

  return (
    <div className="page">
      <div>
        <h1 className="page-title">Meal Plans</h1>
        <p className="page-sub">Track and view generated meal plans for all participants.</p>
      </div>

      {/* Stat cards */}
      {!loading && !error && total > 0 && (
        <StatCards total={total} ready={ready} generating={generating} noPlan={noPlan} failed={failed} />
      )}

      {noMenu.size > 0 && (
        <div className="flex items-center gap-2.5 rounded-[14px] border border-red-200 bg-red-50 px-4 py-2.5 text-[15px] font-medium text-red-700 dark:border-red-900 dark:bg-red-950/30 dark:text-red-400">
          <AlertCircle className="h-[18px] w-[18px] shrink-0" />
          {noMenu.size === 1 ? "1 participant has" : `${noMenu.size} participants have`} no menu for today or any later day.
        </div>
      )}

      {/* Table */}
      {loading ? (
        <div className="rounded-xl border overflow-hidden">
          <div className="h-10 bg-muted/50 border-b" />
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="h-14 border-b bg-muted/20 animate-pulse" />
          ))}
        </div>
      ) : error ? (
        <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
          {error}
        </div>
      ) : participants.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-24 text-center">
          <p className="text-base font-medium">No participants yet</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Add participants from the{" "}
            <Link href="/dashboard/users" className="text-primary underline underline-offset-2">
              Users
            </Link>{" "}
            page.
          </p>
        </div>
      ) : (
        <div className="panel flex-1">
          <div className="flex-1 overflow-x-auto">
          <table className="data-table min-w-[900px]">
            <thead>
              <tr>
                <th className="w-[13%]">Participant</th>
                <th className="w-[24%]">Name</th>
                <th className="w-[25%]">Status</th>
                <th className="w-[16%]">Last Updated</th>
                <th className="!text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {participants.map((p) => {
                const { label, className } = statusLabel(p);
                const inProgress = isInProgressStatus(p.plan_status);
                const hasReady = hasUsablePlan(p);
                const hasFailed = isFailedStatus(p.plan_status, p.plan_status_stale);
                const canAct = p.can_manage !== false && (p.status ?? "active") === "active";
                return (
                  <tr key={p.user_id}>
                    <td className="id">{p.participant_id}</td>
                    <td className="name">
                      {p.display_name ?? "—"}
                      <StudyStatusPill status={p.status} className="ml-2" />
                      <RecruitedBy name={p.recruited_by} className="ml-2" />
                    </td>
                    <td>
                      <span className={`pill ${className}`}>
                        {inProgress && (
                          <span className="h-1.5 w-1.5 rounded-full border border-current border-t-transparent animate-spin" />
                        )}
                        {label}
                      </span>
                      {noMenu.has(p.user_id) && !inProgress && (
                        <span className="pill pill-bad ml-2">
                          No menu today
                        </span>
                      )}
                      {noGl.has(p.user_id) && !inProgress && <span className="pill pill-warn ml-2">No GL</span>}
                    </td>
                    <td className="whitespace-nowrap text-muted-foreground">
                      {fmtDate(p.last_plan_at)}
                    </td>
                    <td>
                      <div className="flex items-center justify-end gap-4">
                        <Link
                          href={`/dashboard/preferences?user=${encodeURIComponent(p.user_id)}`}
                          className="text-link"
                        >
                          Preferences
                        </Link>
                        {hasReady && (
                          <Link
                            href={`/dashboard/recommendations?user=${encodeURIComponent(p.user_id)}`}
                            className="btn btn-solid w-[104px]"
                          >
                            View Plan
                          </Link>
                        )}
                        {hasFailed && canAct && (
                          <button
                            type="button"
                            onClick={() => retryPlan(p)}
                            disabled={retryingId === p.user_id}
                            className="btn btn-line w-[104px]"
                            title={hasReady ? "Retry next missing week" : undefined}
                          >
                            {retryingId === p.user_id ? "Retrying..." : "Retry"}
                          </button>
                        )}
                        {!hasReady && !hasFailed && !inProgress && canAct && (
                          <Link
                            href={`/onboarding?participant_id=${encodeURIComponent(p.user_id)}`}
                            className="btn btn-line w-[104px]"
                          >
                            Onboard
                          </Link>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          </div>
          <div className="panel-foot">
            {total} participant{total !== 1 ? "s" : ""}
          </div>
        </div>
      )}
    </div>
  );
}
