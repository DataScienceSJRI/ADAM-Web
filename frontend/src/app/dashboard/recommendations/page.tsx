"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { ThumbsUp, ThumbsDown, MessageCircle, Send, X } from "lucide-react";
import { createClient } from "@/lib/supabase/client";
import { isAdminUser } from "@/lib/staff";
import { fetchAll } from "@/lib/fetch-all";
import { formatIST } from "@/lib/utils";

// ─── Types ────────────────────────────────────────────────────────────────────

type RecommendationRow = {
  Pkey: number;
  plan_id: string | null;
  user_id: string | null;
  Date: string | null;
  Timings: string | null;
  Food_Name: string | null;
  Food_Name_desc: string | null;
  Food_Qty: number | null;
  R_desc: string | null;
  WeekNo: number | null;
  Energy_kcal: number | null;
};

type PlanOption = {
  plan_id: string;
  owner_id: string | null;
  start_date: string | null;
  created_at: string | null;
  row_count: number;
  max_pkey: number;
  onboarding_id: string | null;
};

type MealReaction = {
  id: number;
  plan_id: string;
  recommendation_pkey: number | null;
  date: string | null;
  timings: string | null;
  user_id: string;
  reaction: string;
};

type MealComment = {
  id: number;
  plan_id: string;
  date: string;
  timings: string | null;
  user_id: string;
  comment: string;
  created_at: string;
};

type UserProfile = {
  user_id: string;
  display_name: string | null;
};

type GLRow = {
  Date: string;
  Meal_Time: string;
  Recipe_Code: string | null;
  GL: number | null;
  Meal_GL: number | null;
  GI_Avg: number | null;
  Portion_optimal: number | null;
};


// ─── Avatar ───────────────────────────────────────────────────────────────────

const AVATAR_COLORS = [
  "bg-blue-500", "bg-emerald-500", "bg-violet-500", "bg-amber-500",
  "bg-rose-500", "bg-cyan-600", "bg-fuchsia-500", "bg-lime-600",
];

function avatarColor(uid: string) {
  const n = uid.split("").reduce((a, c) => a + c.charCodeAt(0), 0);
  return AVATAR_COLORS[n % AVATAR_COLORS.length];
}

function Avatar({ userId, displayName, size = "sm" }: { userId: string; displayName?: string | null; size?: "sm" | "md" }) {
  const label = displayName ?? userId.split("@")[0];
  const initials = label.slice(0, 2).toUpperCase();
  const sz = size === "sm" ? "h-5 w-5 text-[9px]" : "h-8 w-8 text-xs";
  return (
    <div
      className={`${sz} ${avatarColor(userId)} rounded-full flex items-center justify-center text-white font-bold flex-shrink-0 ring-2 ring-background`}
      title={label}
    >
      {initials}
    </div>
  );
}

// ─── Constants ────────────────────────────────────────────────────────────────

const MEAL_ORDER = ["Breakfast", "Lunch", "Dinner", "Snacks"];

// ─── Page ─────────────────────────────────────────────────────────────────────

export default function RecommendationsPage() {
  const searchParams = useSearchParams();
  const planParam = searchParams.get("plan");
  const userParam = searchParams.get("user");

  const [rows, setRows] = useState<RecommendationRow[]>([]);
  const [plans, setPlans] = useState<PlanOption[]>([]);
  const [activePlanId, setActivePlanId] = useState<string | null>(null);
  const [activeWeek, setActiveWeek] = useState<number | "all" | null>("all");
  const [reactions, setReactions] = useState<MealReaction[]>([]);
  const [comments, setComments] = useState<MealComment[]>([]);
  const [glData, setGlData] = useState<GLRow[]>([]);
  const [glLoadedFor, setGlLoadedFor] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<Record<string, UserProfile>>({});
  const [currentUser, setCurrentUser] = useState<UserProfile | null>(null);
  const [participantName, setParticipantName] = useState<string | null>(null);
  const [selectedMeal, setSelectedMeal] = useState<{ date: string; timing: string } | null>(null);
  const [ownerFilter, setOwnerFilter] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [seesEveryone, setSeesEveryone] = useState(false);

  // ── Load recommendations + user profile ─────────────────────────────────────
  useEffect(() => {
    async function load() {
      const supabase = createClient();
      const { data: { user } } = await supabase.auth.getUser();
      if (!user?.email) return;

      const isAdmin = await isAdminUser(supabase, user.email);
      setSeesEveryone(isAdmin);
      // userParam lets coordinators view a specific participant's plan
      const targetUserId = userParam ?? (isAdmin ? null : user.email);
      const recQuery = () => {
        const q = supabase
          .from("Recommendation")
          .select("Pkey, plan_id, user_id, onboarding_id, Date, Timings, Food_Name, Food_Name_desc, Food_Qty, R_desc, WeekNo, Energy_kcal")
          .order("Pkey", { ascending: false });
        return targetUserId ? q.eq("user_id", targetUserId) : q;
      };
      // One person's plans in full. With no one chosen, only the newest rows: the
      // whole study is far too much to load for one screen.
      const { data: myRecData, error: recErr } = targetUserId
        ? await fetchAll<RecommendationRow>((from, to) => recQuery().range(from, to))
        : await recQuery().limit(1000);

      if (recErr) { setError(recErr.message); setLoading(false); return; }

      const allRows = (myRecData ?? []) as RecommendationRow[];

      // Build plan list
      const planMap = new Map<string, PlanOption>();
      for (const row of allRows) {
        const pid = row.plan_id ?? "unknown";
        if (!planMap.has(pid)) {
          planMap.set(pid, {
            plan_id: pid, owner_id: row.user_id ?? null,
            start_date: row.Date, created_at: null,
            row_count: 0, max_pkey: row.Pkey,
            onboarding_id: (row as any).onboarding_id ?? null,
          });
        }
        const p = planMap.get(pid)!;
        p.row_count++;
        if (row.Pkey > p.max_pkey) p.max_pkey = row.Pkey;
        if (row.Date && (!p.start_date || row.Date < p.start_date)) p.start_date = row.Date;
      }

      const onbIds = [...new Set([...planMap.values()].map(p => p.onboarding_id).filter(Boolean))] as string[];
      if (onbIds.length > 0) {
        const { data: sessions } = await supabase
          .from("BE_Onboarding_Sessions").select("onboarding_id, created_at").in("onboarding_id", onbIds);
        const sm = new Map((sessions ?? []).map(s => [s.onboarding_id, s.created_at]));
        for (const p of planMap.values()) {
          if (p.onboarding_id) p.created_at = sm.get(p.onboarding_id) ?? null;
        }
      }

      const planList = [...planMap.values()].sort((a, b) => b.max_pkey - a.max_pkey);

      const matched = planParam ? planList.find(p => p.plan_id === planParam) : null;
      const selectedPid = matched?.plan_id ?? planList[0]?.plan_id ?? null;

      const { data: allProfileData } = await supabase
        .from("UserProfiles").select("user_id, display_name").in("user_id", [user.email]);
      const profileMap: Record<string, UserProfile> = {};
      for (const p of (allProfileData ?? []) as UserProfile[]) profileMap[p.user_id] = p;

      // Ensure current user has a profile
      const myProfile: UserProfile = profileMap[user.email] ?? { user_id: user.email, display_name: null };
      if (!profileMap[user.email]) {
        await supabase.from("UserProfiles").upsert({ user_id: user.email });
      }

      if (userParam) {
        const { data: roleRow } = await supabase
          .from("UserRoles")
          .select("display_name")
          .eq("user_id", userParam)
          .maybeSingle();
        setParticipantName(roleRow?.display_name ?? null);
      }

      setRows(allRows);
      setPlans(planList);
      setActivePlanId(selectedPid);
      setActiveWeek("all");
      setCurrentUser(myProfile);
      setProfiles({ ...profileMap, [user.email]: myProfile });
      setLoading(false);
    }
    load();
  }, [planParam]);

  // ── Load reactions, comments, GL + nutrient data when plan changes ──────────
  useEffect(() => {
    if (!activePlanId) return;
    setGlData([]);
    async function loadSocial() {
      const supabase = createClient();
      const [reactRes, commentRes, glRes] = await Promise.all([
        supabase.from("MealReactions").select("*").eq("plan_id", activePlanId).limit(5000),
        supabase.from("MealComments").select("*").eq("plan_id", activePlanId).order("created_at").limit(5000),
        supabase.from("FinalSummary").select("Date, Meal_Time, Recipe_Code, GL, Meal_GL, GI_Avg, Portion_optimal").eq("plan_id", activePlanId).limit(5000),
      ]);
      const allReacts = (reactRes.data ?? []) as MealReaction[];
      const allComments = (commentRes.data ?? []) as MealComment[];

      const uids = [...new Set([...allReacts.map(r => r.user_id), ...allComments.map(c => c.user_id)])];
      if (uids.length > 0) {
        const { data: profileData } = await supabase
          .from("UserProfiles").select("user_id, display_name").in("user_id", uids);
        const map: Record<string, UserProfile> = {};
        for (const p of (profileData ?? []) as UserProfile[]) map[p.user_id] = p;
        setProfiles(prev => ({ ...prev, ...map }));
      }

      setReactions(allReacts);
      setComments(allComments);
      setGlData((glRes.data ?? []) as GLRow[]);
      if (!glRes.error) setGlLoadedFor(activePlanId);
    }
    loadSocial();
  }, [activePlanId]);

  useEffect(() => { setSelectedMeal(null); setActiveWeek("all"); }, [activePlanId]);

  // ── Reaction handlers ────────────────────────────────────────────────────────
  async function handleItemReaction(pkey: number, myReaction: string | null, reaction: "liked" | "disliked") {
    if (!currentUser || !activePlanId) return;
    const supabase = createClient();
    const next = myReaction === reaction ? null : reaction;
    setReactions(prev => {
      const filtered = prev.filter(r => !(r.recommendation_pkey === pkey && r.user_id === currentUser.user_id));
      return next ? [...filtered, { id: -Date.now(), plan_id: activePlanId, recommendation_pkey: pkey, date: null, timings: null, user_id: currentUser.user_id, reaction: next }] : filtered;
    });
    await supabase.from("MealReactions").delete().eq("plan_id", activePlanId).eq("recommendation_pkey", pkey).eq("user_id", currentUser.user_id);
    if (next) await supabase.from("MealReactions").insert({ plan_id: activePlanId, recommendation_pkey: pkey, user_id: currentUser.user_id, reaction: next });
    // The planner does not read MealReactions, so a reaction to a dish on one's
    // own plan is also saved where it does look. Whole-meal reactions are not:
    // the planner would then drop every dish in that meal, rice included.
    const row = rows.find(r => r.Pkey === pkey);
    if (row?.user_id === currentUser.user_id && row.Food_Name_desc && row.Timings) {
      await fetch("/api/plan/reaction/card", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ recommendation_pkey: pkey, recipe_code: row.Food_Name_desc, meal_time: row.Timings, reaction: next }),
      });
    }
  }

  async function handleComboReaction(date: string, timing: string, myReaction: string | null, reaction: "liked" | "disliked") {
    if (!currentUser || !activePlanId) return;
    const supabase = createClient();
    const next = myReaction === reaction ? null : reaction;
    setReactions(prev => {
      const filtered = prev.filter(r => !(r.date === date && r.timings === timing && r.recommendation_pkey == null && r.user_id === currentUser.user_id));
      return next ? [...filtered, { id: -Date.now(), plan_id: activePlanId, recommendation_pkey: null, date, timings: timing, user_id: currentUser.user_id, reaction: next }] : filtered;
    });
    await supabase.from("MealReactions").delete().eq("plan_id", activePlanId).eq("date", date).eq("timings", timing).is("recommendation_pkey", null).eq("user_id", currentUser.user_id);
    if (next) await supabase.from("MealReactions").insert({ plan_id: activePlanId, date, timings: timing, recommendation_pkey: null, user_id: currentUser.user_id, reaction: next });
  }

  // ── Comment handler ──────────────────────────────────────────────────────────
  async function handleAddComment(date: string, timing: string, text: string) {
    if (!currentUser || !activePlanId || !text.trim()) return;
    const supabase = createClient();

    // Optimistic update — show immediately regardless of DB response
    const optimistic: MealComment = {
      id: -Date.now(),
      plan_id: activePlanId,
      date,
      timings: timing,
      user_id: currentUser.user_id,
      comment: text.trim(),
      created_at: new Date().toISOString(),
    };
    setComments(prev => [...prev, optimistic]);
    setProfiles(prev => ({ ...prev, [currentUser.user_id]: currentUser }));

    await supabase
      .from("MealComments")
      .insert({ plan_id: activePlanId, date, timings: timing, user_id: currentUser.user_id, comment: text.trim() });
  }

  // ── Render ───────────────────────────────────────────────────────────────────
  if (loading) return (
    <div className="space-y-4">
      <h1 className="page-title">Recommendations</h1>
      <div className="space-y-2">{[1, 2, 3].map(i => <div key={i} className="h-20 rounded-lg border bg-muted/30 animate-pulse" />)}</div>
    </div>
  );

  if (error) return (
    <div className="space-y-4">
      <h1 className="page-title">Recommendations</h1>
      <div className="rounded-lg border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">Failed to load: {error}</div>
    </div>
  );

  if (rows.length === 0) return (
    <div className="space-y-4">
      <h1 className="page-title">Recommendations</h1>
      <div className="flex flex-col items-center justify-center rounded-xl border border-dashed py-24 text-center">
        <p className="text-base font-medium">No recommendations yet</p>
        <p className="mt-1 text-sm text-muted-foreground">Generate a plan to see your 7-day meal recommendations.</p>
      </div>
    </div>
  );

  const activeRows = rows.filter(r => (r.plan_id ?? "unknown") === activePlanId);
  const weeks = [...new Set(activeRows.map(r => r.WeekNo).filter(w => w != null))].sort((a, b) => (a ?? 0) - (b ?? 0)) as number[];
  const weekRows = activeWeek === "all" ? activeRows : activeRows.filter(r => r.WeekNo === activeWeek);

  const byDate: Record<string, Record<string, RecommendationRow[]>> = {};
  for (const row of weekRows) {
    const d = row.Date ?? "Unknown";
    const t = row.Timings ?? "Other";
    if (!byDate[d]) byDate[d] = {};
    if (!byDate[d][t]) byDate[d][t] = [];
    byDate[d][t].push(row);
  }
  const sortedDates = Object.keys(byDate).sort();

  // Build GL lookup maps
  // "Date|Meal_Time|Recipe_Code" → { GL, GI_Avg }
  const glItemMap = new Map<string, { GL: number | null; GI_Avg: number | null; Portion_optimal: number | null }>();
  // "Date|Meal_Time" → Meal_GL
  const mealGlMap = new Map<string, number | null>();
  for (const g of glData) {
    const mealKey = `${g.Date ?? ""}|${g.Meal_Time ?? ""}`;
    if (g.Recipe_Code) {
      glItemMap.set(`${mealKey}|${g.Recipe_Code}`, { GL: g.GL, GI_Avg: g.GI_Avg, Portion_optimal: g.Portion_optimal });
    }
    if (!mealGlMap.has(mealKey)) {
      mealGlMap.set(mealKey, g.Meal_GL);
    }
  }


  // Every day uses the same meal rows, so lunch lines up with lunch across the week.
  const timingsInView = [...new Set(sortedDates.flatMap(d => Object.keys(byDate[d])))];
  const timingRows = MEAL_ORDER.filter(t => timingsInView.includes(t)).concat(timingsInView.filter(t => !MEAL_ORDER.includes(t)));
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());

  const selectedMealRows = selectedMeal ? byDate[selectedMeal.date]?.[selectedMeal.timing] : null;
  const selectedComments = selectedMeal
    ? comments.filter(c => c.date === selectedMeal.date && c.timings === selectedMeal.timing)
    : [];

  return (
    <div className="page">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
      <div>
        <h1 className="page-title">Recommendations</h1>
        <p className="page-sub">
          {userParam
            ? <>
                <span className="font-medium text-foreground font-mono">{userParam}</span>
                {participantName && (
                  <span className="text-foreground"> · {participantName}</span>
                )}
                {" — 7-day meal plan."}
              </>
            : "Your personalised 7-day meal plan."}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-3">

      {/* Admin: owner tabs */}
      {seesEveryone && plans.length > 0 && (() => {
        const owners = [...new Set(plans.map(p => p.owner_id).filter(Boolean))] as string[];
        if (owners.length <= 1) return null;
        return (
          <div className="space-y-1">
            <p className="text-xs font-medium text-muted-foreground">Filter by user</p>
            <div className="flex flex-wrap gap-1.5">
              <button
                onClick={() => { setOwnerFilter(null); setActivePlanId(plans[0]?.plan_id ?? null); }}
                className={`rounded-full px-3 py-1 text-xs font-medium transition-colors border ${ownerFilter === null ? "bg-primary text-primary-foreground border-primary" : "bg-background text-muted-foreground border-border hover:text-foreground"}`}
              >
                All
              </button>
              {owners.map(owner => (
                <button
                  key={owner}
                  onClick={() => {
                    setOwnerFilter(owner);
                    const first = plans.find(p => p.owner_id === owner);
                    if (first) setActivePlanId(first.plan_id);
                  }}
                  className={`rounded-full px-3 py-1 text-xs font-medium transition-colors border ${ownerFilter === owner ? "bg-primary text-primary-foreground border-primary" : "bg-background text-muted-foreground border-border hover:text-foreground"}`}
                >
                  {owner.split("@")[0]}
                </button>
              ))}
            </div>
          </div>
        );
      })()}

      {/* Plan selector */}
      {plans.length > 0 && (() => {
        const visiblePlans = ownerFilter ? plans.filter(p => p.owner_id === ownerFilter) : plans;
        return (
          <div className="flex items-center gap-2">
            <label htmlFor="plan-select" className="whitespace-nowrap text-sm font-medium text-muted-foreground">
              Plan
            </label>
            <select
              id="plan-select"
              value={activePlanId ?? ""}
              onChange={(e) => setActivePlanId(e.target.value)}
              className="h-10 max-w-xs rounded-xl border border-[#bcd6c8] bg-card px-3 text-sm font-medium text-foreground focus:outline-none focus:ring-2 focus:ring-primary/40 dark:border-border"
            >
              {visiblePlans.map((plan, i) => {
                const label = i === 0 ? "Latest Plan" : `Plan ${visiblePlans.length - i}`;
                const date = plan.created_at
                  ? formatIST(plan.created_at, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
                  : plan.start_date ?? "";
                return (
                  <option key={plan.plan_id} value={plan.plan_id}>
                    {label}{date ? ` · ${date}` : ""}
                  </option>
                );
              })}
            </select>
          </div>
        );
      })()}

      {/* Week selector */}
      {weeks.length > 1 && (
        <div className="flex gap-1 rounded-lg bg-muted p-1 w-fit">
          <button onClick={() => setActiveWeek("all")}
            className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${activeWeek === "all" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>
            All
          </button>
          {weeks.map(w => (
            <button key={w} onClick={() => setActiveWeek(w)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${activeWeek === w ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}>
              Week {w}
            </button>
          ))}
        </div>
      )}


      </div>
      </div>

      {glLoadedFor === activePlanId && !glData.some((g) => g.GL != null || g.Meal_GL != null) && (
        <div className="rounded-[14px] border border-amber-300 bg-amber-50 px-4 py-2.5 text-[15px] font-medium text-amber-800 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-300">
          No GL has been worked out for this plan.
        </div>
      )}

      <div className="flex flex-1 flex-col gap-4 xl:flex-row">
      {/* Day columns */}
      <div className="flex min-w-0 flex-1 flex-col overflow-x-auto">
        <div
          className="grid flex-1 gap-x-2"
          style={{
            gridTemplateColumns: `repeat(${sortedDates.length}, minmax(0, 1fr))`,
            gridTemplateRows: `auto repeat(${timingRows.length}, minmax(min-content, 1fr))`,
            minWidth: sortedDates.length * 122,
          }}
        >
          {sortedDates.map(date => (
            <DayColumn
              key={date}
              date={date}
              isToday={date === today}
              timingRows={timingRows}
              mealMap={byDate[date]}
              reactions={reactions}
              comments={comments}
              selectedMeal={selectedMeal}
              onSelectMeal={setSelectedMeal}
              mealGlMap={mealGlMap}
            />
          ))}
        </div>
      </div>

      {/* Detail panel */}
      {selectedMeal && selectedMealRows && (
        <MealDetailPanel
          date={selectedMeal.date}
          timing={selectedMeal.timing}
          mealRows={selectedMealRows}
          reactions={reactions}
          comments={selectedComments}
          profiles={profiles}
          currentUser={currentUser}
          glItemMap={glItemMap}
          mealGL={mealGlMap.get(`${selectedMeal.date}|${selectedMeal.timing}`) ?? null}
          onItemReact={handleItemReaction}
          onComboReact={handleComboReaction}
          onAddComment={(text) => handleAddComment(selectedMeal.date, selectedMeal.timing, text)}
          onClose={() => setSelectedMeal(null)}
        />
      )}
      </div>
    </div>
  );
}

// ─── Day column ───────────────────────────────────────────────────────────────

function DayColumn({
  date, isToday, timingRows, mealMap, reactions, comments, selectedMeal, onSelectMeal, mealGlMap,
}: {
  date: string;
  isToday: boolean;
  timingRows: string[];
  mealMap: Record<string, RecommendationRow[]>;
  reactions: MealReaction[];
  comments: MealComment[];
  selectedMeal: { date: string; timing: string } | null;
  onSelectMeal: (m: { date: string; timing: string } | null) => void;
  mealGlMap: Map<string, number | null>;
}) {
  const d = new Date(date + "T00:00:00");

  // Daily GL = sum of all Meal_GL values for this date
  const dailyGL = timingRows.reduce<number | null>((acc, t) => {
    const val = mealMap[t] ? mealGlMap.get(`${date}|${t}`) : null;
    if (val == null) return acc;
    return (acc ?? 0) + val;
  }, null);

  return (
    <div className="grid grid-rows-subgrid overflow-hidden rounded-2xl border bg-card" style={{ gridRow: `span ${timingRows.length + 1}` }}>
      {/* Date header */}
      <div className={`border-b px-2 py-2.5 text-center ${isToday ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground"}`}>
        <p className="text-xs font-semibold uppercase tracking-wide">
          {d.toLocaleDateString("en-IN", { weekday: "short" })}
        </p>
        <p className={`text-2xl font-bold leading-tight ${isToday ? "" : "text-foreground"}`}>{d.getDate()}</p>
        <p className="text-[13px]">
          {d.toLocaleDateString("en-IN", { month: "short" })}
          {dailyGL != null && (
            <> · <span className={`font-bold ${isToday ? "" : "text-foreground"}`} title="Daily GL">GL {Math.round(dailyGL)}</span></>
          )}
        </p>
      </div>

      {/* Meal slots */}
      {timingRows.map(timing => {
        const mealRows = mealMap[timing];
        if (!mealRows) return <div key={timing} className="border-b last:border-b-0" />;
        const comboReacts = reactions.filter(r => r.date === date && r.timings === timing && r.recommendation_pkey == null);
        const likedBy = comboReacts.filter(r => r.reaction === "liked");
        const dislikedBy = comboReacts.filter(r => r.reaction === "disliked");
        const commentCount = comments.filter(c => c.date === date && c.timings === timing).length;
        const isSelected = selectedMeal?.date === date && selectedMeal?.timing === timing;
        const mealGL = mealGlMap.get(`${date}|${timing}`);

        return (
          <button
            key={timing}
            onClick={() => onSelectMeal(isSelected ? null : { date, timing })}
            aria-pressed={isSelected}
            className={`flex w-full cursor-pointer flex-col items-stretch justify-start gap-1.5 border-b px-3 py-3 text-left transition-colors last:border-b-0 ${
              isSelected ? "bg-accent ring-2 ring-inset ring-primary" : "hover:bg-muted/60"
            }`}
          >
            <span className="flex flex-wrap items-center justify-between gap-x-2">
              <span className="text-xs font-bold uppercase tracking-wide text-primary">{timing}</span>
              {mealGL != null && (
                <span className="text-xs font-semibold text-muted-foreground" title="Meal GL">
                  GL {mealGL.toFixed(1)}
                </span>
              )}
            </span>
            {mealRows.map(row => (
              <span key={row.Pkey} className="block break-words text-sm leading-[18px]">{row.Food_Name ?? row.Food_Name_desc ?? "—"}</span>
            ))}

            {/* Reaction + comment counts */}
            {(likedBy.length > 0 || dislikedBy.length > 0 || commentCount > 0) && (
              <span className="flex flex-wrap items-center gap-2 text-xs font-medium">
                {likedBy.length > 0 && (
                  <span className="flex items-center gap-0.5 text-emerald-600">
                    <ThumbsUp className="h-3 w-3" /> {likedBy.length}
                  </span>
                )}
                {dislikedBy.length > 0 && (
                  <span className="flex items-center gap-0.5 text-rose-500">
                    <ThumbsDown className="h-3 w-3" /> {dislikedBy.length}
                  </span>
                )}
                {commentCount > 0 && (
                  <span className="flex items-center gap-0.5 text-muted-foreground">
                    <MessageCircle className="h-3 w-3" /> {commentCount}
                  </span>
                )}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

// ─── Meal detail panel ────────────────────────────────────────────────────────

function MealDetailPanel({
  date, timing, mealRows, reactions, comments, profiles, currentUser,
  glItemMap, mealGL, onItemReact, onComboReact, onAddComment, onClose,
}: {
  date: string;
  timing: string;
  mealRows: RecommendationRow[];
  reactions: MealReaction[];
  comments: MealComment[];
  profiles: Record<string, UserProfile>;
  currentUser: UserProfile | null;
  glItemMap: Map<string, { GL: number | null; GI_Avg: number | null; Portion_optimal: number | null }>;
  mealGL: number | null;
  onItemReact: (pkey: number, myReaction: string | null, reaction: "liked" | "disliked") => void;
  onComboReact: (date: string, timing: string, myReaction: string | null, reaction: "liked" | "disliked") => void;
  onAddComment: (text: string) => void;
  onClose: () => void;
}) {
  const [commentText, setCommentText] = useState("");

  const comboReacts = reactions.filter(r => r.date === date && r.timings === timing && r.recommendation_pkey == null);
  const myComboReact = currentUser ? comboReacts.find(r => r.user_id === currentUser.user_id)?.reaction ?? null : null;
  const comboLiked = comboReacts.filter(r => r.reaction === "liked");
  const comboDisliked = comboReacts.filter(r => r.reaction === "disliked");
  const totalKcal = mealRows.reduce((s, r) => s + (r.Energy_kcal ?? 0), 0);

  function submitComment() {
    if (!commentText.trim()) return;
    onAddComment(commentText);
    setCommentText("");
  }

  return (
    <aside className="panel shrink-0 xl:w-[362px]">
      {/* Header */}
      <div className="flex items-center justify-between px-5 py-3.5 border-b">
        <div>
          <p className="text-[13px] text-muted-foreground">
            {new Date(date + "T00:00:00").toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" })}
          </p>
          <p className="text-xl font-bold">{timing}</p>
        </div>
        <button onClick={onClose} aria-label="Close" className="text-muted-foreground hover:text-foreground p-1.5 rounded-md hover:bg-muted transition-colors">
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex flex-1 flex-col gap-4 p-[18px]">
        {/* Food items */}
        <div className="space-y-2">
          {mealRows.map(row => {
            const itemReacts = reactions.filter(r => r.recommendation_pkey === row.Pkey);
            const myReact = currentUser ? itemReacts.find(r => r.user_id === currentUser.user_id)?.reaction ?? null : null;
            const itemLiked = itemReacts.filter(r => r.reaction === "liked");
            const itemDisliked = itemReacts.filter(r => r.reaction === "disliked");
            const recipeCode = row.Food_Name_desc;
            const glInfo = recipeCode ? glItemMap.get(`${date}|${timing}|${recipeCode}`) : null;

            return (
              <div key={row.Pkey} className="flex items-center gap-3 rounded-[14px] bg-muted px-3.5 py-3">
                <div className="flex-1 min-w-0">
                  <p className="text-[15px] font-semibold">{row.Food_Name ?? row.Food_Name_desc ?? "—"}</p>
                  <div className="flex items-center gap-2 mt-0.5 flex-wrap">
                    <p className="text-[13px] text-muted-foreground">
                      {row.Food_Qty != null && `${row.Food_Qty}${row.R_desc ? ` ${row.R_desc}` : ""}`}
                      {row.Food_Qty != null && row.Energy_kcal != null && " · "}
                      {row.Energy_kcal != null && `${Math.round(row.Energy_kcal)} kcal`}
                    </p>
                    {glInfo?.GL != null && (
                      <span className="text-[13px] text-muted-foreground" title={glInfo.GI_Avg != null ? `GI avg: ${Math.round(glInfo.GI_Avg)}` : undefined}>
                        GL {glInfo.GL.toFixed(1)}
                      </span>
                    )}
                  </div>
                </div>

                {/* Item reactions with avatars */}
                <div className="flex items-center gap-1.5 flex-shrink-0">
                  {itemLiked.length > 0 && (
                    <div className="flex -space-x-1">
                      {itemLiked.map(r => <Avatar key={r.id} userId={r.user_id} displayName={profiles[r.user_id]?.display_name} size="sm" />)}
                    </div>
                  )}
                  <button
                    onClick={() => onItemReact(row.Pkey, myReact, "liked")}
                    aria-label="Like"
                    className={`flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl border bg-card transition-colors ${myReact === "liked" ? "border-emerald-600 text-emerald-600" : "text-muted-foreground hover:text-emerald-600"}`}
                  >
                    <ThumbsUp className="h-4 w-4" />
                  </button>
                  <button
                    onClick={() => onItemReact(row.Pkey, myReact, "disliked")}
                    aria-label="Dislike"
                    className={`flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl border bg-card transition-colors ${myReact === "disliked" ? "border-rose-500 text-rose-500" : "text-muted-foreground hover:text-rose-500"}`}
                  >
                    <ThumbsDown className="h-4 w-4" />
                  </button>
                  {itemDisliked.length > 0 && (
                    <div className="flex -space-x-1">
                      {itemDisliked.map(r => <Avatar key={r.id} userId={r.user_id} displayName={profiles[r.user_id]?.display_name} size="sm" />)}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        {/* Combo reactions + total */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[14px] border px-3.5 py-2.5">
          <div>
            <p className="text-sm text-muted-foreground">
              Total <span className="font-semibold text-foreground">{Math.round(totalKcal)} kcal</span>
            </p>
            {mealGL != null && (
              <p className="text-sm text-muted-foreground">
                Meal GL <span className="font-semibold text-foreground">{mealGL.toFixed(1)}</span>
              </p>
            )}
          </div>
          <div className="flex items-center gap-2">
            <span className="text-xs text-muted-foreground">Rate combo</span>
            {comboLiked.length > 0 && (
              <div className="flex -space-x-1">
                {comboLiked.map(r => <Avatar key={r.id} userId={r.user_id} displayName={profiles[r.user_id]?.display_name} size="sm" />)}
              </div>
            )}
            <button
              onClick={() => onComboReact(date, timing, myComboReact, "liked")}
              aria-label="Like combo"
              className={`flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl border bg-card transition-colors ${myComboReact === "liked" ? "border-emerald-600 text-emerald-600" : "text-muted-foreground hover:text-emerald-600"}`}
            >
              <ThumbsUp className="h-4 w-4" />
            </button>
            <button
              onClick={() => onComboReact(date, timing, myComboReact, "disliked")}
              aria-label="Dislike combo"
              className={`flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl border bg-card transition-colors ${myComboReact === "disliked" ? "border-rose-500 text-rose-500" : "text-muted-foreground hover:text-rose-500"}`}
            >
              <ThumbsDown className="h-4 w-4" />
            </button>
            {comboDisliked.length > 0 && (
              <div className="flex -space-x-1">
                {comboDisliked.map(r => <Avatar key={r.id} userId={r.user_id} displayName={profiles[r.user_id]?.display_name} size="sm" />)}
              </div>
            )}
          </div>
        </div>

        {/* Comments */}
        <div className="flex flex-1 flex-col gap-4">
          <p className="text-[13px] font-bold uppercase tracking-wide text-muted-foreground">
            Comments {comments.length > 0 && `· ${comments.length}`}
          </p>

          {comments.length > 0 && (
            <div className="space-y-4">
              {comments.map(c => {
                const profile = profiles[c.user_id];
                return (
                  <div key={c.id} className="flex gap-3">
                    <Avatar userId={c.user_id} displayName={profile?.display_name} size="md" />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 mb-1">
                        <span className="text-sm font-semibold">
                          {profile?.display_name ?? c.user_id.split("@")[0]}
                        </span>
                        <span className="text-[10px] text-muted-foreground">
                          {formatIST(c.created_at, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}
                        </span>
                      </div>
                      <p className="text-sm leading-relaxed">{c.comment}</p>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Add comment input */}
          <div className="mt-auto flex items-start gap-2.5">
            <div className="flex-1 flex gap-2">
              <input
                value={commentText}
                onChange={e => setCommentText(e.target.value)}
                onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submitComment(); } }}
                placeholder="Add a comment…"
                className="h-11 min-w-0 flex-1 rounded-xl border border-[#bcd6c8] bg-background px-3.5 text-sm focus:outline-none focus:ring-2 focus:ring-ring dark:border-border"
              />
              <button
                onClick={submitComment}
                disabled={!commentText.trim()}
                aria-label="Send comment"
                className="flex h-11 w-11 shrink-0 cursor-pointer items-center justify-center rounded-xl bg-primary text-primary-foreground disabled:opacity-40 hover:bg-primary/90 transition-colors"
              >
                <Send className="h-4 w-4" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
