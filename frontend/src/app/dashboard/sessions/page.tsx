import { Fragment } from "react";
import Link from "next/link";
import { createClient } from "@/lib/supabase/server";
import { redirect } from "next/navigation";
import { formatIST } from "@/lib/utils";
import { isAdminUser } from "@/lib/staff";
import { fetchAll } from "@/lib/fetch-all";

type SessionRow = {
  onboarding_id: string;
  created_at: string;
  user_id: string;
  plan_status: string | null;
  plan_id: string | null;
  basic: { Age: number; Gender: string; Weight: number; Height: number; Hba1c: number | null; Activity_levels: string } | null;
  diet: string | null;
  found_plan_id: string | null;
  recruited_by: string | null;
};

function fmtDate(iso: string) {
  return formatIST(iso, {
    day: "numeric", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

export const metadata = { title: "Session History" };

export default async function SessionsPage() {
  const supabase = await createClient();
  const { data: { user } } = await supabase.auth.getUser();
  if (!user?.email) redirect("/login");

  const isAdmin = await isAdminUser(supabase, user.email);

  // Coordinators see every study participant, but not test accounts.
  const participantIds: Set<string> = new Set();
  if (!isAdmin) {
    const { data: roles } = await supabase
      .from("UserRoles")
      .select("user_id")
      .eq("role", "participant")
      .ilike("participant_id", "A%");
    for (const r of roles ?? []) participantIds.add(r.user_id);
    if (participantIds.size === 0) return <SessionsLayout sessions={[]} />;
  }

  type Session = Pick<SessionRow, "onboarding_id" | "user_id" | "created_at" | "plan_status" | "plan_id">;
  const { data: sessionRows, error: sessErr } = await fetchAll<Session>((from, to) => {
    let q = supabase
      .from("BE_Onboarding_Sessions")
      .select("onboarding_id, user_id, created_at, plan_status, plan_id")
      .order("created_at", { ascending: false })
      .order("onboarding_id");
    if (!isAdmin) q = q.in("user_id", [...participantIds]);
    return q.range(from, to);
  });
  if (sessErr) return <ErrorState message={sessErr.message} />;
  if (!sessionRows?.length) return <SessionsLayout sessions={[]} />;

  const uniqueUserIds = [...new Set(sessionRows.map((s) => s.user_id))];

  // A session that says it succeeded already names its plan. Only the others
  // need their meals looked up, which keeps this page quick as meals pile up.
  const unresolved = sessionRows
    .filter((s) => !(s.plan_status?.startsWith("ok:") && s.plan_id))
    .map((s) => s.onboarding_id);
  const chunks = Array.from({ length: Math.ceil(unresolved.length / 50) }, (_, i) => unresolved.slice(i * 50, i * 50 + 50));

  // Fetch all detail data in parallel
  const [basicRes, prefDetailRes, recResults, rolesRes] = await Promise.all([
    fetchAll<NonNullable<SessionRow["basic"]> & { user_id: string }>((from, to) =>
      supabase
        .from("BE_Basic_Details")
        .select("user_id, Age, Gender, Weight, Height, Hba1c, Activity_levels")
        .in("user_id", uniqueUserIds)
        .order("id")
        .range(from, to)),
    fetchAll<{ user_id: string; onboarding_id: string | null; diet_restrictions: string | null; dietary_type: string | null }>((from, to) =>
      supabase
        .from("BE_Preference_onboarding_details")
        .select("user_id, onboarding_id, diet_restrictions, dietary_type")
        .in("user_id", uniqueUserIds)
        .order("id")
        .range(from, to)),
    Promise.all(chunks.map((ids) =>
      fetchAll<{ onboarding_id: string | null; plan_id: string | null }>((from, to) =>
        supabase
          .from("Recommendation")
          .select("onboarding_id, plan_id")
          .in("onboarding_id", ids)
          .order("Pkey")
          .range(from, to)))),
    // Admins see who recruited each participant; coordinators are always themselves
    isAdmin
      ? supabase.from("UserRoles").select("user_id, role, coordinator_id, display_name")
      : Promise.resolve({ data: null, error: null }),
  ]);
  const failed = recResults.find((r) => r.error)?.error;
  if (failed) return <ErrorState message={failed.message} />;

  const basicMap = new Map<string, SessionRow["basic"]>();
  for (const b of basicRes.data ?? []) {
    if (b.user_id) {
      basicMap.set(b.user_id, {
        Age: b.Age, Gender: b.Gender, Weight: b.Weight,
        Height: b.Height, Hba1c: b.Hba1c, Activity_levels: b.Activity_levels,
      });
    }
  }

  // For diet, prefer the row matching this session's onboarding_id; fall back to any row for the user
  const dietMap = new Map<string, string>();
  for (const d of prefDetailRes.data ?? []) {
    if (!d.user_id) continue;
    const val = d.dietary_type ?? d.diet_restrictions;
    if (!val) continue;
    if (!dietMap.has(d.user_id) || d.onboarding_id) {
      dietMap.set(d.user_id, val);
    }
  }

  const planMap = new Map<string, string>();
  for (const result of recResults) {
    for (const r of result.data ?? []) {
      if (r.plan_id && r.onboarding_id) planMap.set(r.onboarding_id, r.plan_id);
    }
  }

  const staffNames = new Map<string, string>();
  const coordinatorMap = new Map<string, string>();
  for (const r of rolesRes.data ?? []) {
    if (r.role === "participant") {
      if (r.coordinator_id) coordinatorMap.set(r.user_id, r.coordinator_id);
    } else if (r.display_name) {
      staffNames.set(r.user_id, r.display_name);
    }
  }

  const sessions: SessionRow[] = sessionRows.map((s) => {
    const coordinator = isAdmin ? coordinatorMap.get(s.user_id) : user.email;
    return {
      onboarding_id: s.onboarding_id,
      created_at: s.created_at,
      user_id: s.user_id,
      plan_status: s.plan_status ?? null,
      plan_id: s.plan_id ?? null,
      basic: basicMap.get(s.user_id) ?? null,
      diet: dietMap.get(s.user_id) ?? null,
      found_plan_id: planMap.get(s.onboarding_id) ?? null,
      recruited_by: coordinator ? (staffNames.get(coordinator) ?? coordinator.split("@")[0]) : null,
    };
  });

  return <SessionsLayout sessions={sessions} />;
}

function SessionsLayout({ sessions }: { sessions: SessionRow[] }) {
  return (
    <div className="page">
      <div>
        <h1 className="page-title">Session History</h1>
        <p className="page-sub">All onboarding sessions for your participants.</p>
      </div>

      {sessions.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-24 text-center">
          <p className="text-base font-medium">No sessions yet</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Complete onboarding for a participant to see session history here.
          </p>
        </div>
      ) : (
        <div className="panel flex-1">
          <div className="flex-1 overflow-x-auto">
          <table className="data-table min-w-[1100px]">
            <thead>
              <tr>
                <th>Participant</th>
                <th>Recruited by</th>
                <th>Date</th>
                <th>Profile</th>
                <th>Diet</th>
                <th>Meal Plan</th>
              </tr>
            </thead>
            <tbody>
              {sessions.map((s) => (
                <Fragment key={s.onboarding_id}>
                  <tr>
                    <td className="id">{s.user_id}</td>
                    <td>
                      {s.recruited_by ? (
                        <span className="chip">{s.recruited_by}</span>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap">{fmtDate(s.created_at)}</td>
                    <td>
                      {s.basic ? (
                        <span className="whitespace-nowrap">
                          {s.basic.Gender}, {s.basic.Age}y, {s.basic.Weight}kg, {s.basic.Height}cm
                          {s.basic.Hba1c != null && <>, HbA1c: {s.basic.Hba1c}</>}
                        </span>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td>
                      {s.diet ?? "—"}
                    </td>
                    <td>
                      {(() => {
                        const planId = s.found_plan_id ?? (s.plan_status?.startsWith("ok:") ? s.plan_id : null);
                        if (planId) {
                          return (
                            <Link
                              href={`/dashboard/recommendations?plan=${planId}&user=${encodeURIComponent(s.user_id)}`}
                              className="whitespace-nowrap font-bold text-primary hover:underline"
                            >
                              View Meals →
                            </Link>
                          );
                        }
                        if (s.plan_status === "generating" || s.plan_status === "optimizing") {
                          return <span className="pill pill-gen">Generating…</span>;
                        }
                        if (
                          s.plan_status?.startsWith("error") ||
                          s.plan_status?.includes("No solution") ||
                          s.plan_status?.includes("No feasible")
                        ) {
                          return <span className="pill pill-bad" title={s.plan_status}>Failed</span>;
                        }
                        if (s.plan_status) {
                          return <span className="text-muted-foreground">{s.plan_status}</span>;
                        }
                        return <span className="text-muted-foreground">No plan generated</span>;
                      })()}
                    </td>
                  </tr>
                </Fragment>
              ))}
            </tbody>
          </table>
          </div>
          <div className="panel-foot">
            {sessions.length} session{sessions.length !== 1 ? "s" : ""}
          </div>
        </div>
      )}
    </div>
  );
}

function ErrorState({ message }: { message: string }) {
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold tracking-tight">Session History</h1>
      <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
        {message}
      </div>
    </div>
  );
}
