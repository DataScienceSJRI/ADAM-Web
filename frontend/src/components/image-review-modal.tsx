"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import {
  X, Check, Loader2, AlertTriangle,
  ExternalLink, ChevronLeft, ChevronRight, Search, Plus, Trash2,
} from "lucide-react";
import { formatIST, resizedImageUrl } from "@/lib/utils";
import { typedNote } from "@/lib/notes";
import { invalidateReviews } from "@/lib/use-reviews";
import { ParticipantMeal, phoneMeal, type PhotoMealDetail } from "@/components/photo-meal";

const PROCESSING = "__processing__";
const FAILED = "__failed__";

export type MealImageReview = {
  id: string;
  user_id: string;
  diet_recall_id: string;
  pre_image_id: string | null;
  post_image_id: string | null;
  review_status: "pending" | "approved" | "rejected";
  tracked_foods_by_ai: string | null;
  tracked_foods_by_ai_post: string | null;
  consumption_result: string | null;
  reviewed_foods_by_human: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  meal_slot?: string;
  participant_note: string | null;
};

type PlannedItem = {
  Food_Name?: string;
  Food_Name_desc?: string;
  Food_Qty?: number;
  R_desc?: string;
  Energy_kcal?: number;
  GL?: number | null;
  Meal_GL?: number | null;
  Timings?: string;
  Date?: string;
};

type LoggedItem = {
  ID?: string;
  Food_Name?: string;
  Food_Qty?: number | string;
  R_desc?: string;
  Energy_Kcal?: number;
  GL?: number | null;
  notes?: string;
  meal_slot?: string;
  Date?: string;
};

interface MatchCandidate {
  recipe_code: string;
  recipe_name: string | null;
  recipe_category: string | null;
  recipe_description: string | null;
  recipe_weight_g: number | null;
}

interface FoodItem {
  description?: string;
  recipe_name?: string;
  recipe_code?: string;
  quantity_g?: number;
  quantity_g_min?: number;
  quantity_g_max?: number;
  serving_multiplier?: number | null;
  quantity_confidence?: string;
  quantity_method?: string;
  match_status?: string;
  candidates?: MatchCandidate[];
  consumption?: { pre_quantity_g: number; post_quantity_g: number; consumed_g: number };
  food_id?: string;
  name?: string;
  // From the matched recipe's RecipeTagging row: Portion (full-serving size in
  // the recipe's own unit), Portion weight (g), and the unit label. Used to
  // show quantities in the same unit DietRecall stores (Food_Qty / R_desc).
  portion?: number | null;
  recipe_weight_g?: number | null;
  unit_desc?: string | null;
  [key: string]: unknown;
}

interface ParsedAi {
  status: "none" | "processing" | "failed" | "structured" | "text";
  foods: FoodItem[];
  text: string | null;
}

// ─── Recipe picker types ──────────────────────────────────────────────────────

type RecipeHit = { code: string; name: string; category: string | null };
type PendingConversion = { amount: number; kind: "g" | "srv" } | null;

type PickerEntry = {
  id: string;
  query: string;
  results: RecipeHit[];
  searching: boolean;
  selected: { code: string; name: string } | null;
  qty: string;
  unit: string;
  unitLoading: boolean;
  candidates: MatchCandidate[];
  pendingConversion: PendingConversion;
  // Phone meals only: the participant's dish this entry is for, and a GI that
  // replaces the recipe's own.
  itemId?: string;
  dish?: string;
  grams?: number | null;
  gi: string;
};

let _pid = 0;
function newEntry(partial: Partial<PickerEntry> = {}): PickerEntry {
  return {
    id: String(++_pid),
    query: "",
    results: [],
    searching: false,
    selected: null,
    qty: "",
    unit: "g",
    unitLoading: false,
    candidates: [],
    pendingConversion: null,
    gi: "",
    ...partial,
  };
}

function authHeaders(token?: string) {
  return token ? { Authorization: `Bearer ${token}` } : undefined;
}

function initPickers(foods: FoodItem[], phone = false): PickerEntry[] {
  if (foods.length === 0) return [newEntry()];
  return foods.map((f) => {
    // An unmatched dish on a phone meal has no recipe selected yet.
    const selected = (f.recipe_name || f.description) && (!phone || f.recipe_code)
      ? { code: f.recipe_code ?? "", name: f.recipe_name ?? f.description ?? "" }
      : null;

    let qty = "";
    let pendingConversion: PendingConversion = null;
    if (f.consumption) {
      qty = String(Math.round(f.consumption.consumed_g));
      pendingConversion = { amount: f.consumption.consumed_g, kind: "g" };
    } else if (f.serving_multiplier != null) {
      qty = String(parseFloat(f.serving_multiplier.toFixed(2)));
      pendingConversion = { amount: f.serving_multiplier, kind: "srv" };
    } else if (f.quantity_g != null) {
      qty = String(Math.round(f.quantity_g));
      pendingConversion = { amount: f.quantity_g, kind: "g" };
    }

    // Only recipes with a real code can have their unit looked up in
    // RecipeTagging — a plain AI description with no matched recipe stays "g".
    const canFetchUnit = !!(selected && f.recipe_code);
    return newEntry({
      ...(phone ? { itemId: f.food_id, dish: f.name, grams: f.quantity_g ?? null } : {}),
      query: f.recipe_name ?? f.description ?? "",
      selected,
      qty,
      unitLoading: canFetchUnit,
      pendingConversion: canFetchUnit ? pendingConversion : null,
      candidates: f.candidates ?? [],
    });
  });
}
function pickerSourceFoods(review: MealImageReview): FoodItem[] {
  const consumption = parseAi(review.consumption_result);
  if (consumption.status === "structured") return consumption.foods;
  return parseAi(review.tracked_foods_by_ai).foods;
}

type ConfirmedFood = {
  recipe_code: string | null;
  recipe_name: string;
  quantity: number | null;
  unit: string;
  item_id?: string;
  gi?: number | null;
};

function serializePickers(pickers: PickerEntry[]): ConfirmedFood[] {
  return pickers
    .filter((p) => (p.selected?.name ?? p.query).trim())
    .map((p) => ({
      recipe_code: p.selected?.code || null,
      recipe_name: p.selected?.name ?? p.query.trim(),
      quantity: p.qty ? parseFloat(p.qty) : null,
      unit: p.unit,
      ...(p.itemId ? { item_id: p.itemId } : {}),
      ...(p.gi ? { gi: parseFloat(p.gi) } : {}),
    }));
}

function pickersFromConfirmed(foods: ConfirmedFood[]): PickerEntry[] {
  if (foods.length === 0) return [newEntry()];
  return foods.map((f) => newEntry({
    query: f.recipe_name,
    selected: f.recipe_name ? { code: f.recipe_code ?? "", name: f.recipe_name } : null,
    qty: f.quantity != null ? String(f.quantity) : "",
    unit: f.unit || "g",
    itemId: f.item_id,
    gi: f.gi != null ? String(f.gi) : "",
  }));
}

function initialPickers(review: MealImageReview): PickerEntry[] {
  if (review.reviewed_foods_by_human) {
    try {
      const parsed = JSON.parse(review.reviewed_foods_by_human) as ConfirmedFood[];
      if (Array.isArray(parsed) && parsed.length > 0) return pickersFromConfirmed(parsed);
    } catch {
      /* legacy plain-string value */
    }
  }
  return initPickers(pickerSourceFoods(review), !!phoneMeal(review.tracked_foods_by_ai));
}

function formatConfirmedFood(f: ConfirmedFood): string {
  if (!f.quantity || !f.unit) return f.recipe_name;
  return f.unit === "g" ? `${f.recipe_name} (${f.quantity}g)` : `${f.recipe_name} (${f.quantity} ${f.unit})`;
}

/** review.reviewed_foods_by_human is now JSON (ConfirmedFood[]); older rows
 * written before this format existed are a plain display string — show as-is. */
function displayReviewedFoods(raw: string): string {
  try {
    const parsed = JSON.parse(raw) as ConfirmedFood[];
    if (Array.isArray(parsed)) return parsed.map(formatConfirmedFood).join("; ");
  } catch {
    /* legacy plain-string value */
  }
  return raw;
}


function UnitRow({
  entry,
  disabled,
  onChange,
}: {
  entry: PickerEntry;
  disabled: boolean;
  onChange: (partial: Partial<PickerEntry>) => void;
}) {
  return (
    <div className="flex items-center gap-2 pt-0.5">
      <input
        type="number"
        value={entry.qty}
        onChange={(e) => onChange({ qty: e.target.value })}
        disabled={disabled}
        placeholder="Qty"
        min="0"
        step="0.5"
        className="h-11 w-20 rounded-xl border bg-background px-3 text-[15px] focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50 tabular-nums"
      />
      <span className="flex items-center justify-center gap-1 h-11 min-w-[72px] rounded-xl border bg-muted px-3 text-[15px] text-muted-foreground">
        {entry.unitLoading ? <Loader2 className="h-3 w-3 animate-spin" /> : entry.unit}
      </span>
    </div>
  );
}

// ─── RecipeSearchPicker ───────────────────────────────────────────────────────

function RecipeSearchPicker({
  token,
  entry,
  label,
  showGi,
  disabled,
  onChange,
  onRemove,
}: {
  token?: string;
  entry: PickerEntry;
  label: string;
  showGi: boolean;
  disabled: boolean;
  onChange: (partial: Partial<PickerEntry>) => void;
  onRemove: () => void;
}) {
  const [searchQuery, setSearchQuery] = useState("");
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  /** Fetches the recipe's fixed portion unit from RecipeTagging. When `pending`
   * is set (only true for the entry's initial AI-sourced quantity), the qty
   * gets converted from grams/servings into that unit once Portion data is
   * known; otherwise (a coordinator manually swapping the recipe) the qty was
   * already cleared by the caller and is left alone. */
  async function loadUnit(code: string, pending: PendingConversion) {
    try {
      const res = await fetch(`/api/recipes/${encodeURIComponent(code)}/unit`, {
        headers: authHeaders(token),
      });
      if (!res.ok) { onChange({ unitLoading: false }); return; }
      const data = await res.json() as {
        unit?: string | null;
        portion?: number | string | null;
        portion_weight_g?: number | string | null;
      };
      const unit = (data.unit ? String(data.unit).trim() : "") || "g";
      const portion = data.portion != null ? parseFloat(String(data.portion)) : null;
      const portionWeightG = data.portion_weight_g != null ? parseFloat(String(data.portion_weight_g)) : null;

      let qty: string | undefined;
      if (pending && portion) {
        if (pending.kind === "srv") {
          qty = String(parseFloat((pending.amount * portion).toFixed(2)));
        } else if (pending.kind === "g" && portionWeightG) {
          qty = String(parseFloat(((pending.amount / portionWeightG) * portion).toFixed(2)));
        }
      }
      if (pending?.kind === "g" && qty === undefined) qty = unit === "g" ? String(Math.round(pending.amount)) : "";
      onChange({ unit, unitLoading: false, pendingConversion: null, ...(qty !== undefined ? { qty } : {}) });
    } catch {
      onChange({ unitLoading: false });
    }
  }

  useEffect(() => {
    if (entry.selected?.code && entry.unitLoading) {
      loadUnit(entry.selected.code, entry.pendingConversion);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function doSearch(q: string) {
    setSearchQuery(q);
    if (debounceRef.current) clearTimeout(debounceRef.current);
    if (!q.trim()) { onChange({ results: [], searching: false }); return; }
    onChange({ searching: true });
    debounceRef.current = setTimeout(async () => {
      try {
        const res = await fetch(`/api/recipes/search?q=${encodeURIComponent(q)}&page_size=10`, {
          headers: authHeaders(token),
        });
        if (res.ok) {
          const data = await res.json() as { recipes?: { Recipe_Code: string; Recipe_Name: string; Recipe_Category: string }[] };
          const hits: RecipeHit[] = (data.recipes ?? []).map((r) => ({
            code: r.Recipe_Code,
            name: r.Recipe_Name,
            category: r.Recipe_Category ?? null,
          }));
          onChange({ results: hits, searching: false });
        } else {
          onChange({ searching: false });
        }
      } catch {
        onChange({ searching: false });
      }
    }, 300);
  }

  // A phone meal comes with the grams eaten, which stay true whichever recipe the
  // dish turns out to be. Anything else starts with an empty quantity.
  function phoneGrams(): PendingConversion {
    return entry.grams != null ? { amount: entry.grams, kind: "g" } : null;
  }

  function selectHit(r: RecipeHit) {
    const pending = phoneGrams();
    onChange({ selected: { code: r.code, name: r.name }, results: [], qty: "", unit: "g", unitLoading: true, pendingConversion: pending });
    setSearchQuery("");
    loadUnit(r.code, pending);
  }

  function selectCandidate(c: MatchCandidate) {
    const name = c.recipe_name ?? c.recipe_code;
    const pending = phoneGrams();
    onChange({ selected: { code: c.recipe_code, name }, qty: "", unit: "g", unitLoading: true, pendingConversion: pending });
    loadUnit(c.recipe_code, pending);
  }

  function clearSelected() {
    onChange({ selected: null, qty: "", unit: "g", unitLoading: false, pendingConversion: null });
    setSearchQuery("");
  }

  // Show search results when typing, otherwise show candidates
  const showSearchResults = searchQuery.trim().length > 0;
  const listItems: { code: string; name: string; category?: string | null }[] = showSearchResults
    ? entry.results
    : entry.candidates.map((c) => ({ code: c.recipe_code, name: c.recipe_name ?? c.recipe_code, category: c.recipe_category ?? null }));

  const confirmed = !!entry.selected;

  return (
    <div className={`rounded-xl border p-3 space-y-2 transition-colors ${
      confirmed
        ? "bg-emerald-50/60 border-emerald-300 dark:bg-emerald-950/20 dark:border-emerald-700"
        : "bg-background"
    }`}>
      {/* Row: label + tick/remove */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-1.5">
          {confirmed && <Check className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400 shrink-0" />}
          <p className={`text-xs font-semibold uppercase tracking-wide ${confirmed ? "text-emerald-700 dark:text-emerald-400" : "text-muted-foreground"}`}>{label}</p>
        </div>
        {!disabled && (
          <button onClick={onRemove} className="text-muted-foreground hover:text-red-500 transition-colors p-0.5">
            <Trash2 className="h-3 w-3" />
          </button>
        )}
      </div>

      {/* Selected chip */}
      {entry.selected && (
        <div className="flex items-start gap-1.5 rounded-lg bg-emerald-100 border border-emerald-300 dark:bg-emerald-900/30 dark:border-emerald-700 px-2.5 py-1.5">
          <Check className="h-3 w-3 mt-0.5 text-emerald-600 dark:text-emerald-400 shrink-0" />
          <span className="text-sm font-medium break-words flex-1 text-emerald-800 dark:text-emerald-300">{entry.selected.name}</span>
          {!disabled && (
            <button onClick={clearSelected} className="text-emerald-500 hover:text-emerald-700 dark:hover:text-emerald-300 transition-colors shrink-0 mt-0.5">
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      )}

      {/* Search input */}
      {!disabled && (
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground pointer-events-none" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => doSearch(e.target.value)}
            placeholder={entry.selected ? "Search to change…" : "Search recipe…"}
            className="h-11 w-full rounded-xl border bg-background pl-7 pr-7 text-[15px] focus:outline-none focus:ring-2 focus:ring-ring placeholder:text-muted-foreground/50"
          />
          {entry.searching && (
            <Loader2 className="absolute right-2 top-1/2 -translate-y-1/2 h-3 w-3 animate-spin text-muted-foreground" />
          )}
          {!entry.searching && searchQuery && (
            <button
              onClick={() => { setSearchQuery(""); onChange({ results: [] }); }}
              className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      )}

      {/* Candidates list / search results */}
      {!disabled && listItems.length > 0 && (
        <div className="rounded-lg border overflow-hidden divide-y">
          <p className="px-2.5 py-1 text-xs font-semibold text-muted-foreground bg-muted/40 uppercase tracking-wide">
            {showSearchResults ? "Results" : "Suggestions"}
          </p>
          <div className="max-h-36 overflow-y-auto">
            {listItems.map((item) => {
              const isSel = entry.selected?.code === item.code;
              return (
                <button
                  key={item.code}
                  onClick={() => showSearchResults
                    ? selectHit(item as RecipeHit)
                    : selectCandidate({ recipe_code: item.code, recipe_name: item.name, recipe_category: item.category ?? null, recipe_description: null, recipe_weight_g: null })
                  }
                  className={`w-full text-left flex items-center justify-between gap-2 px-2.5 py-1.5 text-sm transition-colors ${
                    isSel
                      ? "bg-primary/10 font-semibold text-primary"
                      : "hover:bg-muted/60 text-foreground"
                  }`}
                >
                  <span className="truncate">{item.name}</span>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {item.category && <span className="text-xs text-muted-foreground">{item.category}</span>}
                    {isSel && <Check className="h-3 w-3 text-primary" />}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* No results message */}
      {!disabled && showSearchResults && !entry.searching && entry.results.length === 0 && (
        <p className="text-[13px] text-muted-foreground text-center py-1">No recipes found</p>
      )}

      {/* Quantity + unit */}
      <UnitRow entry={entry} disabled={disabled} onChange={onChange} />
      {showGi && (
        <label className="flex items-center gap-2 text-[13px] text-muted-foreground">
          GI
          <input
            type="number"
            min="0"
            max="120"
            value={entry.gi}
            onChange={(e) => onChange({ gi: e.target.value })}
            disabled={disabled}
            placeholder="recipe's"
            className="h-11 w-28 rounded-xl border bg-background px-3 text-sm focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50 tabular-nums"
          />
        </label>
      )}
    </div>
  );
}

// ─── Helpers ──────────────────────────────────────────────────────────────────

function flattenFoodResult(f: Record<string, unknown>): FoodItem {
  const match = f.match as Record<string, unknown> | undefined;
  if (!match) return f as FoodItem;
  const matched = match.matched as Record<string, unknown> | null | undefined;
  const quantity = f.quantity as Record<string, unknown> | null | undefined;
  const matchedCode = matched?.recipe_code as string | undefined;
  const candidates = ((match.candidates_considered ?? []) as MatchCandidate[])
    .filter((c) => c.recipe_code !== matchedCode);
  return {
    ...f,
    recipe_code: (matchedCode ?? f.recipe_code) as string | undefined,
    recipe_name: (matched?.recipe_name ?? f.recipe_name) as string | undefined,
    description: (matched?.recipe_description ?? f.description) as string | undefined,
    quantity_g: (quantity?.quantity_g ?? f.quantity_g) as number | undefined,
    quantity_g_min: (quantity?.quantity_g_min ?? f.quantity_g_min) as number | undefined,
    quantity_g_max: (quantity?.quantity_g_max ?? f.quantity_g_max) as number | undefined,
    serving_multiplier: (quantity?.serving_multiplier ?? f.serving_multiplier) as number | null | undefined,
    quantity_confidence: (quantity?.quantity_confidence ?? f.quantity_confidence) as string | undefined,
    quantity_method: (quantity?.quantity_method ?? f.quantity_method) as string | undefined,
    match_status: (match?.status ?? f.match_status) as string | undefined,
    portion: (matched?.portion ?? null) as number | null,
    recipe_weight_g: (matched?.recipe_weight_g ?? null) as number | null,
    unit_desc: (matched?.recipe_description ?? null) as string | null,
    candidates,
  } as FoodItem;
}

/** Quantity in the matched recipe's own portion unit (e.g. "1.8 Cup") — the
 * same srv × Portion conversion build_diet_recall_food_rows uses when saving
 * Food_Qty, so the review shows what will land in DietRecall. Falls back to
 * grams ÷ Portion weight (g) when the AI gave no serving multiplier. */
function nativeQuantity(f: FoodItem): { qty: number; unit: string } | null {
  if (f.portion == null || !f.unit_desc) return null;
  const servings = f.consumption
    ? f.recipe_weight_g
      ? f.consumption.consumed_g / f.recipe_weight_g
      : null
    : f.serving_multiplier != null
      ? f.serving_multiplier
      : f.quantity_g != null && f.recipe_weight_g
        ? f.quantity_g / f.recipe_weight_g
        : null;
  if (servings == null) return null;
  return { qty: parseFloat((servings * f.portion).toFixed(2)), unit: f.unit_desc };
}

function parseAi(raw: string | null | undefined): ParsedAi {
  if (!raw) return { status: "none", foods: [], text: null };
  if (raw === PROCESSING) return { status: "processing", foods: [], text: null };
  if (raw === FAILED) return { status: "failed", foods: [], text: null };
  try {
    const p = JSON.parse(raw) as Record<string, unknown>;
    const rawFoods = (p?.foods ?? p?.items ?? p?.identified_foods ?? []) as Record<string, unknown>[];
    if (Array.isArray(rawFoods) && (rawFoods.length > 0 || p.engine === "phone"))
      return { status: "structured", foods: rawFoods.map(flattenFoodResult), text: null };
    return { status: "text", foods: [], text: JSON.stringify(p, null, 2) };
  } catch {
    return { status: "text", foods: [], text: raw };
  }
}

const CONF: Record<string, string> = {
  high: "text-emerald-600 bg-emerald-50 dark:bg-emerald-950/40",
  medium: "text-amber-600 bg-amber-50 dark:bg-amber-950/40",
  low: "text-red-500 bg-red-50 dark:bg-red-950/40",
};

function FoodCard({ f, index }: { f: FoodItem; index: number }) {
  const name = f.recipe_name ?? f.description ?? "Unknown food";
  const desc = f.recipe_name && f.description && f.recipe_name !== f.description ? f.description : null;
  const native = nativeQuantity(f);
  return (
    <div className="flex items-start justify-between gap-3 rounded-xl border px-3.5 py-3 text-[15px]">
      <div className="min-w-0 space-y-0.5">
        <div className="flex items-start gap-2 flex-wrap">
          <span className="text-xs text-muted-foreground tabular-nums bg-muted px-1.5 py-0.5 rounded font-mono shrink-0">{index + 1}</span>
          <p className="font-medium text-[15px] break-words">{name}</p>
        </div>
        {desc && <p className="text-sm text-muted-foreground pl-7 truncate">{desc}</p>}
        {f.match_status && <p className="text-xs text-muted-foreground pl-7 capitalize">{f.match_status}</p>}
      </div>
      <div className="shrink-0 text-right space-y-1">
        {f.consumption ? (
          <>
            <p className="font-semibold text-[15px] tabular-nums">
              {native ? `${native.qty} ${native.unit} eaten` : `${Math.round(f.consumption.consumed_g)} g eaten`}
            </p>
            <p className="text-[13px] text-muted-foreground tabular-nums">
              Served {Math.round(f.consumption.pre_quantity_g)}g → Left {Math.round(f.consumption.post_quantity_g)}g
            </p>
          </>
        ) : f.serving_multiplier != null ? (
          <>
            <p className="font-semibold text-[15px] tabular-nums">
              {native ? `${native.qty} ${native.unit}` : `${parseFloat(f.serving_multiplier.toFixed(2))} srv`}
            </p>
            <p className="text-[13px] text-muted-foreground tabular-nums">
              {parseFloat(f.serving_multiplier.toFixed(2))} srv
              {f.quantity_g != null && ` · ${Math.round(f.quantity_g)} g`}
            </p>
          </>
        ) : f.quantity_g != null ? (
          <>
            <p className="font-semibold text-[15px] tabular-nums">
              {native ? `${native.qty} ${native.unit}` : `${Math.round(f.quantity_g)} g`}
            </p>
            {native ? (
              <p className="text-[13px] text-muted-foreground tabular-nums">{Math.round(f.quantity_g)} g</p>
            ) : (
              f.quantity_g_min != null && f.quantity_g_max != null && (
                <p className="text-xs text-muted-foreground tabular-nums">
                  {Math.round(f.quantity_g_min)}–{Math.round(f.quantity_g_max)} g
                </p>
              )
            )}
          </>
        ) : null}
        {f.quantity_confidence && (
          <span className={`text-xs font-semibold px-1.5 py-0.5 rounded-full ${CONF[f.quantity_confidence] ?? "bg-muted text-muted-foreground"}`}>
            {f.quantity_confidence}
          </span>
        )}
      </div>
    </div>
  );
}

function AiResultsSection({ label, parsed, emptyText }: { label: string; parsed: ParsedAi; emptyText: string }) {
  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold text-muted-foreground uppercase tracking-widest">{label}</p>
        {parsed.status === "structured" && <span className="flex items-center gap-1 text-xs text-emerald-600"><Check className="h-3 w-3" /> Complete</span>}
        {parsed.status === "processing" && <span className="flex items-center gap-1 text-xs text-blue-600"><Loader2 className="h-3 w-3 animate-spin" /> Processing…</span>}
        {parsed.status === "failed" && <span className="flex items-center gap-1 text-xs text-red-500"><AlertTriangle className="h-3 w-3" /> Failed</span>}
      </div>

      {parsed.status === "none" && (
        <p className="text-sm text-muted-foreground italic">{emptyText}</p>
      )}
      {parsed.status === "processing" && (
        <div className="flex items-center gap-3 py-6 justify-center text-muted-foreground">
          <Loader2 className="h-6 w-6 animate-spin text-blue-400 shrink-0" />
          <div>
            <p className="text-[15px] font-medium">Identifying foods…</p>
            <p className="text-sm">Results will appear automatically.</p>
          </div>
        </div>
      )}
      {parsed.status === "failed" && (
        <div className="flex items-center gap-3 py-4 text-muted-foreground">
          <AlertTriangle className="h-5 w-5 text-red-400 shrink-0" />
          <p className="text-[15px]">Identification failed. Enter the foods on the right.</p>
        </div>
      )}

      {parsed.status === "structured" && (
        <div className="space-y-2">
          {parsed.foods.map((f, i) => <FoodCard key={i} f={f} index={i} />)}
        </div>
      )}

      {parsed.status === "text" && parsed.text && (
        <pre className="text-sm font-mono whitespace-pre-wrap break-words bg-muted/30 rounded-lg p-3 max-h-48 overflow-auto">
          {parsed.text}
        </pre>
      )}
    </div>
  );
}

// ─── Main modal ───────────────────────────────────────────────────────────────

export function ImageReviewModal({
  reviews, slotLabel, dateLabel, participantId, token, onClose, onUpdated, readOnly = false,
}: {
  reviews: MealImageReview[];
  slotLabel: string;
  dateLabel: string;
  participantId: string;
  token?: string;
  onClose: () => void;
  onUpdated: (review: MealImageReview) => void;
  /** Someone else's participant: look, but nothing can be changed. */
  readOnly?: boolean;
}) {
  const [idx, setIdx] = useState(0);
  const [review, setReview] = useState<MealImageReview>(reviews[0]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<"approve" | "reject" | "no_food" | null>(null);
  const [plannedItems, setPlannedItems] = useState<PlannedItem[] | null>(null);
  const [plannedLoading, setPlannedLoading] = useState(false);
  const [plannedError, setPlannedError] = useState<string | null>(null);
  const [loggedItems, setLoggedItems] = useState<LoggedItem[] | null>(null);

  // Planned foods AND the participant's own manual log for this date/slot —
  // both come from the same endpoint, fetched once so the coordinator can
  // compare the photo against either without leaving the modal.
  useEffect(() => {
    let cancelled = false;
    async function loadPlanned() {
      setPlannedLoading(true);
      setPlannedError(null);
      try {
        const res = await fetch(`/api/logs/food/${participantId}`, {
          headers: authHeaders(token),
        });
        if (!res.ok) throw new Error("Failed to load planned meals");
        const data = (await res.json()) as { plan?: PlannedItem[]; logs?: LoggedItem[] };
        const dateStr = reviews[0].created_at.slice(0, 10);
        const slot = (reviews[0].meal_slot ?? "").toLowerCase();
        const items = (data.plan ?? []).filter(
          (p) => (p.Date ?? "").slice(0, 10) === dateStr && (p.Timings ?? "").toLowerCase() === slot
        );
        const logged = (data.logs ?? []).filter(
          (l) => (l.Date ?? "").slice(0, 10) === dateStr && (l.meal_slot ?? "").toLowerCase() === slot
        );
        if (!cancelled) { setPlannedItems(items); setLoggedItems(logged); }
      } catch (e) {
        if (!cancelled) setPlannedError(e instanceof Error ? e.message : "Unknown error");
      } finally {
        if (!cancelled) setPlannedLoading(false);
      }
    }
    loadPlanned();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [participantId, token]);

  const phone = phoneMeal(review.tracked_foods_by_ai);
  const [meal, setMeal] = useState<PhotoMealDetail | null>(null);
  const [mealError, setMealError] = useState<string | null>(null);

  useEffect(() => {
    setMeal(null);
    setMealError(null);
    if (!phone) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`/api/feedback/reviews/${review.id}/meal`, { headers: authHeaders(token) });
        if (!res.ok) throw new Error("Could not load the participant's meal");
        const data = (await res.json()) as PhotoMealDetail;
        if (!cancelled) setMeal(data);
      } catch (e) {
        if (!cancelled) setMealError(e instanceof Error ? e.message : "Unknown error");
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [review.id, review.tracked_foods_by_ai, token]);

  const parsed = parseAi(review.tracked_foods_by_ai);
  const parsedPost = parseAi(review.tracked_foods_by_ai_post);
  const parsedConsumption = parseAi(review.consumption_result);

  const [pickers, setPickers] = useState<PickerEntry[]>(() => initialPickers(review));
  const [manualText, setManualText] = useState(review.reviewed_foods_by_human ?? "");

  function updatePicker(id: string, partial: Partial<PickerEntry>) {
    setPickers((prev) => prev.map((p) => (p.id === id ? { ...p, ...partial } : p)));
  }

  function addPicker() {
    setPickers((prev) => [...prev, newEntry()]);
  }

  function removePicker(id: string) {
    setPickers((prev) => prev.length > 1 ? prev.filter((p) => p.id !== id) : prev);
  }

  function navigate(dir: -1 | 1) {
    const n = idx + dir;
    setIdx(n);
    const r = reviews[n];
    setReview(r);
    setManualText(r.reviewed_foods_by_human ?? "");
    setError(null);
    setPickers(initialPickers(r));
    setPendingAction(null);
  }

  const handlePoll = useCallback((u: MealImageReview) => {
    setReview(u);
    setPickers(initialPickers(u));
    onUpdated(u);
    invalidateReviews(u.user_id);
  }, [onUpdated]);

  // Single poll loop covers both the pre- and post-meal AI jobs instead of
  // two independent setIntervals hitting the same /reviews/:id endpoint at
  // once whenever both are "processing" simultaneously. Also skips a tick
  // entirely while the tab is hidden -- no point polling a review nobody is
  // looking at right now; the next visible tick picks up wherever it's at.
  useEffect(() => {
    const prePending = parsed.status === "processing";
    const postPending = parsedPost.status === "processing";
    if (!prePending && !postPending) return;

    const t = setInterval(async () => {
      if (document.visibilityState === "hidden") return;
      try {
        const res = await fetch(`/api/feedback/reviews/${review.id}`, {
          headers: authHeaders(token),
        });
        if (!res.ok) return;
        const u = (await res.json()) as MealImageReview;
        const prePendingNow = u.tracked_foods_by_ai === PROCESSING;
        const postPendingNow = u.tracked_foods_by_ai_post === PROCESSING;
        if ((prePending && !prePendingNow) || (postPending && !postPendingNow)) {
          clearInterval(t);
          handlePoll(u);
        }
      } catch { /* ignore */ }
    }, 5000);
    return () => clearInterval(t);
  }, [review.id, parsed.status, parsedPost.status, token, handlePoll]);

  async function doAction(act: string, extra: Record<string, unknown> = {}) {
    setBusy(act); setError(null);
    try {
      const res = await fetch(`/api/feedback/reviews/${review.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", ...authHeaders(token) },
        body: JSON.stringify({ action: act, ...extra }),
      });
      const data = (await res.json()) as MealImageReview & { detail?: string };
      if (!res.ok) throw new Error(data.detail ?? "Action failed");
      setReview(data); onUpdated(data);
      // Keep the shared reviews list (food-logs-client.tsx, etc.) in sync --
      // without this, any action taken here was invisible to other pages/
      // tabs reading from the same /api/feedback/reviews cache.
      invalidateReviews(data.user_id);
      if (act === "check_consumption") setPickers(initialPickers(data));
      if (act === "approve" || act === "reject" || act === "no_food") onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unknown error");
    } finally {
      setBusy(null);
    }
  }

  function handleApprove() {
    const usePickers = parsed.status === "structured" || parsed.status === "none" || parsed.status === "failed";
    const human = usePickers
      ? JSON.stringify(serializePickers(pickers))
      : manualText.trim();
    doAction("approve", { reviewed_foods_by_human: human && human !== "[]" ? human : null });
  }

  const approved = review.review_status === "approved";
  const rejected = review.review_status === "rejected";
  const pending = !approved && !rejected;
  const usePickers = parsed.status === "structured" || parsed.status === "none" || parsed.status === "failed";
  const canCheckConsumption = parsed.status === "structured" && parsedPost.status === "structured";

  return (
    <div
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-3 lg:p-6"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="bg-background flex h-full w-full flex-col overflow-hidden rounded-[20px] shadow-2xl">

        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b bg-card px-[22px] py-3">
          <div>
            <p className="text-xl font-bold capitalize">{slotLabel}</p>
            <p className="text-sm text-muted-foreground">
              {dateLabel} · uploaded {formatIST(review.created_at, { hour: "2-digit", minute: "2-digit" })}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {reviews.length > 1 && (
              <div className="flex items-center gap-0.5 text-sm text-muted-foreground border rounded-lg overflow-hidden">
                <button onClick={() => navigate(-1)} disabled={idx === 0}
                  className="px-2 py-1.5 hover:bg-muted disabled:opacity-30 transition-colors">
                  <ChevronLeft className="h-3.5 w-3.5" />
                </button>
                <span className="px-1 tabular-nums">{idx + 1}/{reviews.length}</span>
                <button onClick={() => navigate(1)} disabled={idx === reviews.length - 1}
                  className="px-2 py-1.5 hover:bg-muted disabled:opacity-30 transition-colors">
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
            <span className={`text-[13px] px-2.5 py-1 rounded-full font-semibold ${
              approved ? "bg-emerald-100 text-emerald-700" :
              rejected ? "bg-red-100 text-red-700" :
              "bg-amber-100 text-amber-700"
            }`}>
              {approved ? "Approved" : rejected ? "Rejected" : "Pending"}
            </span>
            <button onClick={onClose} aria-label="Close" className="btn btn-line h-11 w-11 px-0">
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* 3-panel body */}
        <div className="grid min-h-0 flex-1 overflow-y-auto divide-y lg:grid-cols-[minmax(0,1fr)_360px_360px] lg:divide-x lg:divide-y-0 lg:overflow-hidden">

          {/* Left — Images + AI results */}
          <div className="space-y-4 p-[22px] lg:overflow-auto">

            {/* Images */}
            <div className={`grid gap-3 ${phone ? "grid-cols-1" : "grid-cols-2"}`}>
              {[
                { label: phone ? "Photo" : "Pre-meal", url: review.pre_image_id },
                ...(phone ? [] : [{ label: "Post-meal", url: review.post_image_id }]),
              ].map(({ label, url }) => (
                <div key={label}>
                  <p className="text-xs font-semibold text-muted-foreground uppercase tracking-widest mb-1.5">{label}</p>
                  {url ? (
                    <a href={resizedImageUrl(url, 1600, 80) ?? url} target="_blank" rel="noopener noreferrer" className="group relative block">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={resizedImageUrl(url, 1200, 80) ?? url} alt={label}
                        className="h-[min(640px,58vh)] w-full rounded-[14px] border bg-muted object-contain transition-opacity group-hover:opacity-90" />
                      <span className="absolute top-2 right-2 opacity-0 group-hover:opacity-100 bg-black/60 rounded-md p-1 transition-opacity">
                        <ExternalLink className="h-3 w-3 text-white" />
                      </span>
                    </a>
                  ) : (
                    <div className="rounded-xl border border-dashed bg-muted/20 flex h-[min(640px,58vh)] items-center justify-center text-sm text-muted-foreground">
                      No image
                    </div>
                  )}
                </div>
              ))}
            </div>

            {review.participant_note && (
              <div className="rounded-xl border bg-muted/30 px-3.5 py-3 space-y-1">
                <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wide">Participant&apos;s note</p>
                <p className="text-sm whitespace-pre-wrap">{review.participant_note}</p>
              </div>
            )}

            <div className="border-t" />

            {/* The participant's dishes, or the server's AI results for an older review */}
            {phone ? (
              <ParticipantMeal meal={meal} error={mealError} />
            ) : (
              <>
                <AiResultsSection
                  label="AI Identification — Pre-meal"
                  parsed={parsed}
                  emptyText="No analysis yet."
                />

                <div className="border-t" />

                <AiResultsSection
                  label="AI Identification — Post-meal"
                  parsed={parsedPost}
                  emptyText={review.post_image_id ? "No analysis yet." : "No post-meal photo uploaded yet."}
                />
              </>
            )}

            {parsedConsumption.status === "structured" && (
              <>
                <div className="border-t" />
                <AiResultsSection
                  label="Consumption (Pre − Post)"
                  parsed={parsedConsumption}
                  emptyText=""
                />
              </>
            )}

            {review.reviewed_foods_by_human && (
              <div className="rounded-xl border border-emerald-200 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-950/20 px-3.5 py-3 space-y-1">
                <p className="text-xs font-semibold text-emerald-700 dark:text-emerald-400 uppercase tracking-wide">Verified record</p>
                <p className="text-sm whitespace-pre-wrap">{displayReviewedFoods(review.reviewed_foods_by_human)}</p>
                {review.reviewed_at && (
                  <p className="text-xs text-muted-foreground">{formatIST(review.reviewed_at)}</p>
                )}
              </div>
            )}
          </div>

          {/* Right — Coordinator panel */}
          <div className="flex min-h-0 flex-col">
            <div className="flex-1 space-y-3 p-[22px] lg:overflow-auto">

              <p className="text-xs font-semibold text-muted-foreground uppercase tracking-widest">
                {approved ? "Verified foods" : "Verify foods"}
              </p>

              {/* Recipe pickers (structured or none status) */}
              {usePickers && (
                <>
                  {pickers.map((entry, i) => (
                    <RecipeSearchPicker
                      key={entry.id}
                      token={token}
                      entry={entry}
                      label={entry.dish ?? `Food ${i + 1}`}
                      showGi={!!phone}
                      disabled={readOnly || approved || rejected}
                      onChange={(partial) => updatePicker(entry.id, partial)}
                      onRemove={() => removePicker(entry.id)}
                    />
                  ))}

                  {pending && !readOnly && (
                    <button
                      onClick={addPicker}
                      className="w-full flex items-center justify-center gap-1.5 rounded-xl border border-dashed py-2 text-sm text-muted-foreground hover:text-foreground hover:border-foreground/30 transition-colors"
                    >
                      <Plus className="h-3.5 w-3.5" />
                      Add food
                    </button>
                  )}
                </>
              )}

              {/* Fallback textarea for text/failed */}
              {!usePickers && (
                <div className="space-y-1.5">
                  <textarea
                    rows={5}
                    value={manualText}
                    onChange={(e) => setManualText(e.target.value)}
                    disabled={readOnly || approved || rejected}
                    placeholder="e.g. 2 idli (~120g), 1 bowl sambar (~200g)"
                    className="w-full rounded-lg border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring resize-none disabled:opacity-50 disabled:cursor-not-allowed placeholder:text-muted-foreground/50"
                  />
                  {pending && (
                    <p className="text-xs text-muted-foreground">Saved as verified record on approval.</p>
                  )}
                </div>
              )}
            </div>

            {/* Sticky footer */}
            <div className="shrink-0 space-y-2 border-t bg-card px-[22px] py-4">
              {error && <p className="text-sm text-red-500 text-center">{error}</p>}

              {pending && !phone && !readOnly && (
                <button
                  onClick={() => doAction("check_consumption")}
                  disabled={!!busy || !canCheckConsumption}
                  title={canCheckConsumption ? undefined : "Both pre and post identification must complete first"}
                  className="w-full flex items-center justify-center gap-1.5 rounded-lg border border-blue-200 text-blue-700 dark:text-blue-400 dark:border-blue-800 py-2 text-sm font-semibold hover:bg-blue-50 dark:hover:bg-blue-950/30 transition-colors disabled:opacity-50"
                >
                  {busy === "check_consumption"
                    ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    : <Check className="h-3.5 w-3.5" />}
                  Check Consumption
                </button>
              )}

              {readOnly ? (
                <p className="text-center text-sm text-muted-foreground">Only the person who recruited this participant, or an admin, can review this.</p>
              ) : pendingAction ? (
                <div className="flex items-center justify-between gap-2 rounded-lg border px-3 py-2">
                  <span className="text-sm font-medium">
                    {pendingAction === "approve" ? "Approve this meal log?"
                      : pendingAction === "no_food" ? "No food in the photo? The meal counts as 0 kcal."
                      : "Reject this meal log?"}
                  </span>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <button
                      onClick={() => setPendingAction(null)}
                      disabled={!!busy}
                      className="rounded-md border px-2.5 py-1 text-[13px] font-semibold hover:bg-muted transition-colors disabled:opacity-50"
                    >
                      Cancel
                    </button>
                    <button
                      onClick={() => { const a = pendingAction; setPendingAction(null); if (a === "approve") handleApprove(); else if (a) doAction(a); }}
                      disabled={!!busy}
                      className={`rounded-md text-white px-2.5 py-1 text-[13px] font-semibold transition-colors disabled:opacity-50 ${
                        pendingAction === "approve" ? "bg-emerald-600 hover:bg-emerald-700" : "bg-red-600 hover:bg-red-700"
                      }`}
                    >
                      Confirm
                    </button>
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-2">
                  <button
                    onClick={() => setPendingAction(phone ? "no_food" : "reject")}
                    disabled={!!busy || rejected || (!!phone && approved)}
                    className="h-[52px] rounded-xl border border-red-300 text-[15px] font-bold text-red-700 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30 transition-colors disabled:opacity-50"
                  >
                    {phone ? (busy === "no_food" ? "Saving…" : "No food")
                      : busy === "reject" ? "Rejecting…" : rejected ? "Rejected" : "Reject"}
                  </button>
                  <button
                    onClick={() => setPendingAction("approve")}
                    disabled={!!busy || approved}
                    className="h-[52px] rounded-xl bg-emerald-700 text-[15px] font-bold text-white hover:bg-emerald-800 transition-colors disabled:opacity-50"
                  >
                    {busy === "approve" ? "Approving…" : approved ? "Approved" : "Approve"}
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Right — Planned foods for this date/slot, for comparison against the photo */}
          <div className="space-y-3 p-[22px] lg:overflow-auto">
            <p className="text-xs font-semibold text-muted-foreground uppercase tracking-widest">
              Planned
            </p>
            {plannedLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
            {plannedError && <p className="text-sm text-red-500">{plannedError}</p>}
            {!plannedLoading && !plannedError && plannedItems?.length === 0 && (
              <p className="text-sm text-muted-foreground italic">No plan for this slot.</p>
            )}
            {plannedItems && plannedItems.length > 0 && (
              <>
                {plannedItems.map((p, i) => (
                  <div key={i} className="rounded-lg border px-3 py-2 space-y-0.5">
                    <p className="text-sm font-medium break-words">{p.Food_Name ?? "—"}</p>
                    {p.R_desc && <p className="text-xs text-muted-foreground">{p.R_desc}</p>}
                    <div className="flex items-center justify-between pt-0.5">
                      <span className="text-sm tabular-nums">{p.Food_Qty ?? "—"}</span>
                      <span className="flex items-center gap-1.5 shrink-0">
                        {p.GL != null && (
                          <span className="text-xs text-blue-600 dark:text-blue-400 tabular-nums">GL {p.GL.toFixed(1)}</span>
                        )}
                        {p.Energy_kcal != null && (
                          <span className="text-xs text-muted-foreground tabular-nums">{Math.round(p.Energy_kcal)} kcal</span>
                        )}
                      </span>
                    </div>
                  </div>
                ))}
                <p className="text-xs text-muted-foreground text-right pt-1">
                  {Math.round(plannedItems.reduce((s, p) => s + (p.Energy_kcal ?? 0), 0))} kcal planned
                  {(() => {
                    const mealGl = plannedItems.find((p) => p.Meal_GL != null)?.Meal_GL;
                    return mealGl != null ? ` · ${mealGl.toFixed(1)} GL for meal` : "";
                  })()}
                </p>
              </>
            )}

            <div className="border-t pt-3">
              <p className="text-xs font-semibold text-muted-foreground uppercase tracking-widest mb-2">
                Logged
              </p>
              {plannedLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
              {!plannedLoading && !plannedError && loggedItems?.length === 0 && (
                <p className="text-sm text-muted-foreground italic">No manual log for this slot.</p>
              )}
              {loggedItems && loggedItems.length > 0 && (
                <>
                  {loggedItems.map((l, i) => {
                    const skipped = l.notes === "skipped" || (!l.Food_Name && !l.notes);
                    return (
                      <div key={l.ID ?? i} className="rounded-lg border px-3 py-2 space-y-0.5 mb-1.5">
                        {skipped ? (
                          <p className="text-sm font-medium text-red-500">Skipped</p>
                        ) : (
                          <>
                            <p className="text-sm font-medium break-words">{l.Food_Name ?? "—"}</p>
                            {typedNote(l.notes) && (
                              <p className="text-xs text-muted-foreground italic">&ldquo;{l.notes}&rdquo;</p>
                            )}
                            <div className="flex items-center justify-between pt-0.5">
                              <span className="text-sm tabular-nums">{l.Food_Qty ?? "—"} {l.R_desc ?? ""}</span>
                              <span className="flex items-center gap-1.5 shrink-0">
                                {l.GL != null && (
                                  <span className="text-xs text-blue-600 dark:text-blue-400 tabular-nums">GL {l.GL.toFixed(1)}</span>
                                )}
                                {l.Energy_Kcal != null && (
                                  <span className="text-xs text-muted-foreground tabular-nums">{Math.round(l.Energy_Kcal)} kcal</span>
                                )}
                              </span>
                            </div>
                          </>
                        )}
                      </div>
                    );
                  })}
                  <p className="text-xs text-muted-foreground text-right pt-1">
                    {Math.round(loggedItems.reduce((s, l) => s + (l.Energy_Kcal ?? 0), 0))} kcal logged
                    {(() => {
                      const glItems = loggedItems.filter((l) => l.GL != null);
                      if (glItems.length === 0) return "";
                      const totalGl = glItems.reduce((s, l) => s + (l.GL ?? 0), 0);
                      return ` · ${totalGl.toFixed(1)} GL logged`;
                    })()}
                  </p>
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
