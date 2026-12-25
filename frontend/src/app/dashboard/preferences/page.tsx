"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { createClient } from "@/lib/supabase/client";
import { formatIST } from "@/lib/utils";
import { ThumbsDown, ThumbsUp } from "lucide-react";

const MEAL_TIMES = ["Breakfast", "Lunch", "Dinner", "Snacks"] as const;

type Session = {
  onboarding_id: string;
  created_at: string;
};

type PrefRow = {
  id: number;
  meal_time: string | null;
  dish_type: string | null;
  sub_category: string | null;
  Reaction: string | null;
};

type DetailsRow = {
  id: number;
  breakfast_time: string | null;
  lunch_time: string | null;
  dinner_time: string | null;
  dietary_type: string | null;
  step_count: number | null;
  diet_restrictions: string | null;
};

export default function PreferencesPage() {
  return (
    <Suspense fallback={
      <div className="space-y-4">
        <h1 className="page-title">Preferences</h1>
        <div className="space-y-2">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-16 rounded-lg border bg-muted/30 animate-pulse" />
          ))}
        </div>
      </div>
    }>
      <PreferencesContent />
    </Suspense>
  );
}

function PreferencesContent() {
  const searchParams = useSearchParams();
  const targetUserParam = searchParams.get("user");

  const [sessions, setSessions] = useState<Session[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [prefs, setPrefs] = useState<PrefRow[]>([]);
  const [details, setDetails] = useState<DetailsRow | null>(null);
  const [subCatNames, setSubCatNames] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [prefLoading, setPrefLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [viewingUser, setViewingUser] = useState<string | null>(null);

  // Load sessions + subcategory map when target user changes
  useEffect(() => {
    setSessions([]);
    setSelectedId(null);
    setPrefs([]);
    setDetails(null);
    setLoading(true);
    let cancelled = false;
    async function fetchSessions() {
      const supabase = createClient();
      const { data: { user } } = await supabase.auth.getUser();
      if (!user || cancelled) return;

      const queryUserId = targetUserParam ?? user.email!;
      setViewingUser(targetUserParam ?? null);

      const [sessRes, subCatRes] = await Promise.all([
        supabase
          .from("BE_Onboarding_Sessions")
          .select("onboarding_id, created_at")
          .eq("user_id", queryUserId)
          .order("created_at", { ascending: false })
          .limit(100),
        supabase
          .from("SubCategory_Onboarding")
          .select("Code, SubCategory")
          .limit(5000),
      ]);

      if (cancelled) return;

      if (sessRes.error) { setError(sessRes.error.message); setLoading(false); return; }

      const rows = (sessRes.data ?? []) as Session[];
      setSessions(rows);

      if (!subCatRes.error && subCatRes.data) {
        const map: Record<string, string> = {};
        for (const row of subCatRes.data as { Code: string; SubCategory: string | null }[]) {
          if (row.Code) map[row.Code] = row.SubCategory ?? row.Code;
        }
        setSubCatNames(map);
      }

      if (rows.length > 0) {
        setSelectedId(rows[0].onboarding_id); // default to latest
      } else {
        setLoading(false);
      }
    }
    fetchSessions();
    return () => { cancelled = true; };
  }, [targetUserParam]);

  // Load prefs + details whenever selected session changes
  useEffect(() => {
    if (!selectedId) return;
    let cancelled = false;
    setPrefLoading(true);

    async function fetchPrefs() {
      const supabase = createClient();
      const [prefsRes, detailsRes] = await Promise.all([
        supabase
          .from("BE_Preference_onboarding")
          .select("id, meal_time, dish_type, sub_category, Reaction")
          .eq("onboarding_id", selectedId)
          .order("id", { ascending: true })
          .limit(5000),
        supabase
          .from("BE_Preference_onboarding_details")
          .select("id, breakfast_time, lunch_time, dinner_time, dietary_type, step_count, diet_restrictions")
          .eq("onboarding_id", selectedId)
          .maybeSingle(),
      ]);

      if (cancelled) return;

      if (prefsRes.error) setError(prefsRes.error.message);
      else setPrefs((prefsRes.data as PrefRow[]) ?? []);

      setDetails(!detailsRes.error && detailsRes.data ? (detailsRes.data as DetailsRow) : null);
      setPrefLoading(false);
      setLoading(false);
    }

    fetchPrefs();
    return () => { cancelled = true; };
  }, [selectedId]);

  if (loading) {
    return (
      <div className="space-y-4">
        <h1 className="page-title">Preferences</h1>
        <div className="space-y-2">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-16 rounded-lg border bg-muted/30 animate-pulse" />
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="space-y-4">
        <h1 className="page-title">Preferences</h1>
        <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
          Failed to load preferences: {error}
        </div>
      </div>
    );
  }


  return (
    <div className="page">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div>
          <h1 className="page-title">Preferences</h1>
          <p className="page-sub">
            {viewingUser ? (
              <><span className="font-mono font-semibold text-foreground">{viewingUser}</span> — meal preferences from onboarding.</>
            ) : (
              "Your meal preferences from onboarding."
            )}
          </p>
        </div>

        {/* Session selector */}
        {sessions.length > 0 && (
          <div className="flex items-center gap-3">
            <label htmlFor="session-select" className="whitespace-nowrap text-sm font-medium text-muted-foreground">Session</label>
            <select
              id="session-select"
              value={selectedId ?? ""}
              onChange={(e) => setSelectedId(e.target.value)}
              className="h-10 rounded-xl border border-[#bcd6c8] bg-card px-3 text-sm font-medium focus:outline-none focus:ring-2 focus:ring-ring dark:border-border"
            >
              {sessions.map((s, i) => (
                <option key={s.onboarding_id} value={s.onboarding_id}>
                  #{sessions.length - i} —{" "}
                  {formatIST(s.created_at, {
                    day: "numeric", month: "short", year: "numeric",
                  })}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {prefLoading ? (
        <div className="space-y-2">
          {[1, 2].map((i) => (
            <div key={i} className="h-12 rounded-lg border bg-muted/30 animate-pulse" />
          ))}
        </div>
      ) : (
        <>
          {/* Lifestyle details */}
          {details && (
            <section className="space-y-2.5">
              <h2 className="text-[17px] font-bold">Lifestyle Details</h2>
              <dl className="grid grid-cols-2 overflow-hidden rounded-[18px] border bg-card md:grid-cols-3 xl:grid-cols-6 [&>div]:mb-[-1px] [&>div]:mr-[-1px]">
                {details.dietary_type && (
                  <div className="border-b border-r px-[18px] py-3.5">
                    <dt className="text-[13px] text-muted-foreground">Dietary Type</dt>
                    <dd className="text-lg font-bold">{details.dietary_type}</dd>
                  </div>
                )}
                {details.diet_restrictions && (
                  <div className="border-b border-r px-[18px] py-3.5">
                    <dt className="text-[13px] text-muted-foreground">Diet Restrictions</dt>
                    <dd className="text-lg font-bold">{details.diet_restrictions}</dd>
                  </div>
                )}
                {details.step_count != null && (
                  <div className="border-b border-r px-[18px] py-3.5">
                    <dt className="text-[13px] text-muted-foreground">Daily Steps</dt>
                    <dd className="text-lg font-bold">{details.step_count?.toLocaleString()}</dd>
                  </div>
                )}
                {details.breakfast_time && (
                  <div className="border-b border-r px-[18px] py-3.5">
                    <dt className="text-[13px] text-muted-foreground">Breakfast Time</dt>
                    <dd className="text-lg font-bold">{details.breakfast_time}</dd>
                  </div>
                )}
                {details.lunch_time && (
                  <div className="border-b border-r px-[18px] py-3.5">
                    <dt className="text-[13px] text-muted-foreground">Lunch Time</dt>
                    <dd className="text-lg font-bold">{details.lunch_time}</dd>
                  </div>
                )}
                {details.dinner_time && (
                  <div className="border-b border-r px-[18px] py-3.5">
                    <dt className="text-[13px] text-muted-foreground">Dinner Time</dt>
                    <dd className="text-lg font-bold">{details.dinner_time}</dd>
                  </div>
                )}
              </dl>
            </section>
          )}

          {/* Meal preferences */}
          <section className="flex flex-1 flex-col gap-2.5">
            <h2 className="text-[17px] font-bold">Meal Preferences</h2>

            {prefs.length === 0 ? (
              <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-16 text-center">
                <p className="text-base font-medium">No preferences recorded</p>
                <p className="mt-1 text-sm text-muted-foreground">
                  Complete onboarding to record your meal preferences.
                </p>
              </div>
            ) : (
              <div className="grid flex-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
                {MEAL_TIMES.map((mt) => {
                  const rows = prefs.filter((p) => p.meal_time === mt);
                  return (
                    <div key={mt} className="panel">
                      <h3 className="flex items-center gap-2.5 border-b bg-muted px-[18px] py-3 text-base font-bold">
                        {mt}
                        {rows.length > 0 && (
                          <span className="rounded-full bg-primary/10 px-2.5 text-[13px] font-bold">{rows.length}</span>
                        )}
                      </h3>
                      {rows.length === 0 ? (
                        <p className="px-[18px] py-4 text-sm text-muted-foreground">No {mt} preferences recorded.</p>
                      ) : (
                        <ul>
                          {rows.map((p) => (
                            <li key={p.id} className="flex min-h-[52px] items-center justify-between gap-3 border-b px-[18px] py-2 last:border-b-0">
                              <span className="text-[15px] font-medium">
                                {(p.sub_category && subCatNames[p.sub_category]) ?? p.sub_category ?? p.dish_type ?? "—"}
                              </span>
                              {p.Reaction && (
                                <span className={`pill ${p.Reaction === "liked" ? "pill-ok" : "pill-bad"}`}>
                                  {p.Reaction === "liked" ? <ThumbsUp className="h-3.5 w-3.5" /> : <ThumbsDown className="h-3.5 w-3.5" />}
                                  {p.Reaction}
                                </span>
                              )}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
