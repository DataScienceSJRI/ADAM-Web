"use client";

// A meal photographed in the app and read on the participant's phone: its ticks,
// and what the participant logged.

import { Check, CheckCheck } from "lucide-react";

export type MatchStatus = "none" | "matched" | "verified";

/** null for a review that is not a phone meal. */
export function phoneMeal(raw: string | null | undefined): { matchStatus: MatchStatus } | null {
  try {
    const p = JSON.parse(raw ?? "") as { engine?: string; match_status?: MatchStatus } | null;
    return p?.engine === "phone" ? { matchStatus: p.match_status ?? "none" } : null;
  } catch {
    return null;
  }
}

export function MealTicks({ status }: { status: MatchStatus }) {
  if (status === "none") return null;
  const verified = status === "verified";
  const label = verified ? "Verified by study staff" : "Matched to study recipes";
  const Icon = verified ? CheckCheck : Check;
  return (
    <span title={label} aria-label={label} className="inline-flex shrink-0 text-emerald-600 dark:text-emerald-400">
      <Icon className="h-3.5 w-3.5" />
    </span>
  );
}

type Item = {
  item_id: string;
  source: "model" | "added" | "packaged";
  model_index: number | null;
  name: string;
  unit: string | null;
  quantity: number | null;
  grams: number | null;
  gi: number | null;
  kcal: number | null;
  gl: number | null;
  removed: boolean;
};

export type PhotoMealDetail = {
  match_status: MatchStatus;
  confirmed: boolean;
  no_food: boolean;
  feedback: string | null;
  items: Item[];
  matches: { item_id: string; recipe_code: string | null }[] | null;
  recipes: Record<string, { name: string | null; gi: number | null }>;
  reading: { status: string; error_kind: string | null; model: string | null; items: { name?: string }[] } | null;
};

const shown = (value: number | null | undefined, digits = 0) => (value == null ? "—" : value.toFixed(digits));

export function ParticipantMeal({ meal, error }: { meal: PhotoMealDetail | null; error: string | null }) {
  if (error) return <p className="text-sm text-red-500">{error}</p>;
  if (!meal) return <p className="text-sm text-muted-foreground">Loading…</p>;
  const matches = new Map((meal.matches ?? []).map((m) => [m.item_id, m.recipe_code]));

  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold text-muted-foreground uppercase tracking-widest">Participant&apos;s meal</p>
        <span className="flex items-center gap-1 text-xs text-muted-foreground">
          {meal.confirmed ? "Confirmed" : "Not confirmed yet"}
          <MealTicks status={meal.match_status} />
        </span>
      </div>

      {meal.no_food && (
        <p className="rounded-xl border px-3.5 py-2.5 text-sm font-medium">
          Marked as no food by study staff. Counts as 0 kcal.
        </p>
      )}
      {meal.reading?.status === "failed" && !meal.no_food && (
        <p className="text-sm text-red-500">The photo could not be read. Enter the foods on the right.</p>
      )}
      {meal.items.length === 0 && meal.reading?.status !== "failed" && (
        <p className="text-sm text-muted-foreground italic">No food listed.</p>
      )}

      <div className="grid gap-3 xl:grid-cols-2">
      {meal.items.map((item) => {
        const said = item.model_index == null ? null : meal.reading?.items[item.model_index]?.name;
        const code = matches.get(item.item_id);
        const recipe = code ? meal.recipes[code] : null;
        return (
          <div key={item.item_id} className={`rounded-xl border px-3.5 py-3 space-y-1 ${item.removed ? "opacity-50" : ""}`}>
            <div className="flex items-start justify-between gap-3">
              <p className={`text-[15px] font-medium break-words ${item.removed ? "line-through" : ""}`}>{item.name}</p>
              <p className="shrink-0 text-sm tabular-nums">
                {item.quantity ?? "—"} {item.unit ?? ""} · {shown(item.grams)} g
              </p>
            </div>
            <p className="text-[13px] text-muted-foreground tabular-nums">
              {shown(item.kcal)} kcal · GI {shown(item.gi)} (estimate) · GL {shown(item.gl, 1)}
              {item.source !== "model" && ` · ${item.source}`}
              {item.removed && " · removed by participant"}
            </p>
            {said && said !== item.name && <p className="text-[13px] text-muted-foreground">Model said: {said}</p>}
            {code && (
              <p className="text-[13px] text-emerald-700 dark:text-emerald-400">
                Matched: {recipe?.name ?? code}
                {recipe?.gi != null && ` · study GI ${recipe.gi}`}
              </p>
            )}
          </div>
        );
      })}
      </div>

      {meal.feedback && <p className="text-[13px] text-muted-foreground">Participant rated the reading: {meal.feedback}</p>}
    </div>
  );
}
