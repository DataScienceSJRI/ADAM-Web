"use client";

import { useState, useCallback, useEffect, useRef } from "react";
import { AlertCircle, RefreshCw, Utensils } from "lucide-react";
import { formatIST } from "@/lib/utils";

const REFRESH_MS = 60_000;

export type FlaggedParticipant = {
  user_id: string;
  participant_id: string | null;
  display_name: string | null;
  week_start_date: string;
  week_count: number;
  week_limit: number;
};

export function OutsideFoodClient({
  initialFlagged,
  initialError,
}: {
  initialFlagged: FlaggedParticipant[];
  initialError: string | null;
}) {
  const [flagged, setFlagged] = useState<FlaggedParticipant[]>(initialFlagged);
  const [error, setError] = useState<string | null>(initialError);
  const [loading, setLoading] = useState(false);
  const inFlightRef = useRef(false);

  const load = useCallback(async (showSpinner: boolean) => {
    if (inFlightRef.current || (!showSpinner && document.visibilityState === "hidden")) return;
    inFlightRef.current = true;
    if (showSpinner) setLoading(true);
    try {
      const res = await fetch("/api/outside-foods/flagged");
      if (!res.ok) {
        setError("Failed to load flagged participants");
        return;
      }
      setError(null);
      setFlagged(await res.json());
    } catch {
      setError("Failed to load flagged participants");
    } finally {
      inFlightRef.current = false;
      if (showSpinner) setLoading(false);
    }
  }, []);

  const refresh = useCallback(() => load(true), [load]);
  useEffect(() => {
    const interval = setInterval(() => load(false), REFRESH_MS);
    return () => clearInterval(interval);
  }, [load]);

  // Furthest over the limit first.
  const sorted = [...flagged].sort((a, b) => b.week_count - b.week_limit - (a.week_count - a.week_limit));

  return (
    <div className="page">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h1 className="page-title">Outside Food</h1>
          <p className="page-sub">
            Participants who have reached or exceeded their outside-food limit for the current plan week.
          </p>
        </div>
        <button
          type="button"
          onClick={refresh}
          disabled={loading}
          className="btn btn-line btn-lg"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive">
          <AlertCircle className="h-4 w-4" />
          {error}
        </div>
      )}

      {!error && flagged.length === 0 && (
        <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed py-16 text-center text-muted-foreground">
          <Utensils className="h-8 w-8" />
          <p className="text-sm">No one has hit their outside-food limit this week.</p>
        </div>
      )}

      {flagged.length > 0 && (
        <div className="panel flex-1">
          <div className="flex-1 overflow-x-auto">
          <table className="data-table min-w-[700px]">
            <thead>
              <tr>
                <th>Participant</th>
                <th>Name</th>
                <th>Week starting</th>
                <th>Used / Limit</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((p) => (
                <tr key={p.user_id}>
                  <td className="id">{p.participant_id ?? p.user_id}</td>
                  <td className="name">{p.display_name ?? "—"}</td>
                  <td className="text-muted-foreground">{formatIST(p.week_start_date)}</td>
                  <td>
                    <span
                      className={`pill ${p.week_count > p.week_limit ? "pill-bad" : "pill-warn"}`}
                    >
                      {p.week_count}/{p.week_limit}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      )}
    </div>
  );
}
