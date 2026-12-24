"use client";

import { useEffect, useRef, useState } from "react";
import { Check } from "lucide-react";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { formatIST } from "@/lib/utils";

// Developers' view of one plan run: which stage it is at and what it printed.

type PlanLog = {
  plan_status: string | null;
  job: { state: "queued" | "running"; ahead: number } | null;
  started_at: number | null;
  lines: { t: number; text: string }[];
  log_available: boolean;
  now: number;
};

type Participant = { user_id: string; participant_id: string; display_name: string | null };

type Stage = { step: number | null; headline: string; detail: string; tone?: "done" | "failed" };

const STEPS = ["Queued", "Preparing", "Solving", "Saving", "Done"];
const POLL_MS = 3000;

function isInProgress(status: string | null) {
  return status === "generating" || status === "saving" || Boolean(status?.startsWith("optimizing"));
}

function describe({ plan_status: status, job }: PlanLog): Stage {
  if (job?.state === "queued") {
    return {
      step: 0,
      headline: "Waiting in the queue",
      detail: job.ahead
        ? `${job.ahead} plan job${job.ahead === 1 ? "" : "s"} ahead of this one.`
        : "It is next. If it stays here, check that the plan worker is running.",
    };
  }
  if (status === "generating") {
    return { step: 1, headline: "Preparing the inputs", detail: "Loading the profile, meal choices and food data." };
  }
  if (status?.startsWith("optimizing")) {
    const stage = status.match(/taper relaxation stage (\d+)/)?.[1];
    if (stage) {
      return {
        step: 2,
        headline: `Solving again with fewer limits (stage ${stage})`,
        detail: "No usable menu came out with every tapering limit, so some were dropped.",
      };
    }
    if (status.includes("egg mandate")) {
      return { step: 2, headline: "Solving again with a softer egg rule", detail: "Eggs on at least 3 days instead of every day." };
    }
    if (status.includes("final backup")) {
      return { step: 2, headline: "Last attempt", detail: "The solver now accepts an answer further from the best one." };
    }
    return { step: 2, headline: "Solving the weekly menu", detail: "Searching for a menu that meets every limit." };
  }
  if (status === "saving") {
    return { step: 3, headline: "Saving the menu", detail: "Writing the week's meals to the database." };
  }
  if (status?.startsWith("ok:")) {
    return { step: 4, tone: "done", headline: "Menu ready", detail: `Solver result: ${status.slice(3)}.` };
  }
  if (!status) {
    return { step: null, headline: "Not started", detail: "No plan has been requested for this participant." };
  }
  return { step: null, tone: "failed", headline: "No plan was made", detail: status };
}

function duration(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

function Steps({ current, finished }: { current: number; finished: boolean }) {
  return (
    <ol className="flex items-center gap-1.5 text-xs">
      {STEPS.map((label, i) => {
        const past = i < current || (finished && i === current);
        const active = i === current && !finished;
        return (
          <li key={label} className="flex flex-1 flex-col gap-1.5">
            <span className={`h-1.5 rounded-full ${past ? "bg-emerald-500" : active ? "animate-pulse bg-sky-500" : "bg-muted"}`} />
            <span className={`flex items-center gap-1 ${active ? "font-medium" : "text-muted-foreground"}`}>
              {past && <Check className="h-3 w-3" />}
              {label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function PlanLogBody({ participant }: { participant: Participant }) {
  const [data, setData] = useState<PlanLog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const follow = useRef(true); // stays at the newest line until you scroll up

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const res = await fetch(`/api/plan/log?user_id=${encodeURIComponent(participant.user_id)}`, { cache: "no-store" });
        const body = await res.json().catch(() => ({}));
        if (stopped) return;
        if (res.status === 401 || res.status === 403) {
          setError("Only admin accounts can see plan logs.");
          return;
        }
        if (!res.ok) throw new Error();
        setData(body);
        setError(null);
        if (!body.job && !isInProgress(body.plan_status)) return; // finished: nothing more will come
      } catch {
        if (stopped) return;
        setError("Could not load the log. Trying again.");
      }
      timer = setTimeout(poll, POLL_MS);
    }
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [participant.user_id]);

  useEffect(() => {
    const el = logRef.current;
    if (el && follow.current) el.scrollTop = el.scrollHeight;
  }, [data]);

  const stage = data ? describe(data) : null;
  const queued = data?.job?.state === "queued";
  const busy = data ? Boolean(data.job) || isInProgress(data.plan_status) : false;
  // While a job waits in the queue, the stored lines are still the previous run's.
  const lines = data && !queued ? data.lines : [];
  const last = lines.at(-1);

  return (
    <>
      <SheetHeader className="pr-12">
        <SheetTitle>Plan log · {participant.participant_id}</SheetTitle>
        <SheetDescription>{participant.display_name ?? "Developers' view of the latest plan run"}</SheetDescription>
      </SheetHeader>
      <div className="flex min-h-0 flex-1 flex-col gap-3 px-4 pb-4">
        {error && <p className="rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-xs text-destructive">{error}</p>}
        {!data && !error && <p className="text-sm text-muted-foreground">Loading…</p>}
        {data && stage && (
          <>
            {stage.step !== null && <Steps current={stage.step} finished={stage.tone === "done"} />}
            <div>
              <p className={`text-sm font-semibold ${stage.tone === "failed" ? "text-destructive" : ""}`}>{stage.headline}</p>
              <p className="mt-0.5 break-words text-xs text-muted-foreground">{stage.detail}</p>
            </div>
            {!queued && data.started_at !== null && last && (
              <p className="text-xs text-muted-foreground">
                {busy ? "Running for " : "Took "}
                {duration((busy ? data.now : last.t) - data.started_at)}
                {busy && ` · last output ${duration(data.now - last.t)} ago`}
                {busy && data.plan_status?.startsWith("optimizing") && " · each solver attempt can take up to 10 minutes"}
              </p>
            )}
            {!data.job && data.log_available && isInProgress(data.plan_status) && (
              <p className="text-xs text-amber-700 dark:text-amber-300">
                No job for this run is in the queue. If this does not change, the worker stopped before finishing.
              </p>
            )}
            <div
              ref={logRef}
              onScroll={(e) => {
                const el = e.currentTarget;
                follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
              }}
              className="min-h-0 flex-1 overflow-auto rounded-xl border bg-muted/40 p-3 font-mono text-[11px] leading-relaxed"
            >
              {lines.map((line, i) => (
                <div key={i} className="flex gap-2">
                  <span className="shrink-0 text-muted-foreground">
                    {formatIST(new Date(line.t * 1000), { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })}
                  </span>
                  <span className="min-w-0 whitespace-pre-wrap break-words">{line.text}</span>
                </div>
              ))}
              {lines.length === 0 && (
                <p className="text-muted-foreground">
                  {!data.log_available
                    ? "The log store is not reachable, so only the status is shown."
                    : queued
                      ? "The log starts when the job does."
                      : busy
                        ? "Waiting for the first line…"
                        : "No log for the last run. Logs are kept for 7 days, for runs made after logging was added."}
                </p>
              )}
            </div>
          </>
        )}
      </div>
    </>
  );
}

export function PlanLogSheet({ participant, onClose }: { participant: Participant | null; onClose: () => void }) {
  return (
    <Sheet open={participant !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full sm:max-w-2xl">
        {participant && <PlanLogBody key={participant.user_id} participant={participant} />}
      </SheetContent>
    </Sheet>
  );
}
