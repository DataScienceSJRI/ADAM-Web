import { AlertCircle, CheckCircle, Clock, Users, XCircle } from "lucide-react";

const CARDS = [
  { key: "total", label: "Total", icon: Users, text: "text-foreground", tone: "bg-[#eef6f0] dark:bg-white/10" },
  { key: "ready", label: "Ready", icon: CheckCircle, text: "text-emerald-700 dark:text-emerald-300", tone: "bg-[#e3f3e4] dark:bg-emerald-950/40" },
  { key: "generating", label: "Generating", icon: Clock, text: "text-[#2F5D57] dark:text-[#A7E3D4]", tone: "bg-[#D9F5EF] dark:bg-[#21433d]" },
  { key: "noPlan", label: "No plan", icon: AlertCircle, text: "text-amber-700 dark:text-amber-300", tone: "bg-[#fef3e0] dark:bg-amber-950/40" },
  { key: "failed", label: "Failed", icon: XCircle, text: "text-red-700 dark:text-red-400", tone: "bg-[#fee9e9] dark:bg-red-950/40" },
] as const;

export function StatCards(counts: Record<(typeof CARDS)[number]["key"], number>) {
  return (
    <div className="grid shrink-0 grid-cols-2 gap-3 md:grid-cols-5">
      {CARDS.map(({ key, label, icon: Icon, text, tone }) => (
        <div key={key} className="flex items-center gap-3.5 rounded-[18px] border bg-card px-4 py-[11px]">
          <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${tone} ${text}`}>
            <Icon className="h-5 w-5" />
          </div>
          <div>
            <p className="text-[13px] text-muted-foreground">{label}</p>
            <p className={`text-[22px] font-bold leading-[26px] tabular-nums ${text}`}>{counts[key]}</p>
          </div>
        </div>
      ))}
    </div>
  );
}
