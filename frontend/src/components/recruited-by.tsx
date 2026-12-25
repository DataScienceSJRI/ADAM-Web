import { StudyStatusPill } from "@/components/participant-status";

/** The same, for the narrow participant lists: a line under the name, so the name
 * itself is never squeezed out. */
export function RailNote({ recruiter, status }: { recruiter?: string | null; status?: string | null }) {
  if (!recruiter && (!status || status === "active")) return null;
  return (
    <span className="mt-1 flex items-center justify-between gap-2 text-xs opacity-75">
      <span className="truncate">{recruiter ? `Recruited by ${recruiter}` : ""}</span>
      <StudyStatusPill status={status} />
    </span>
  );
}

// Who enrolled a participant. Shown to admins, who see everyone's participants.
export function RecruitedBy({ name, className = "" }: { name?: string | null; className?: string }) {
  if (!name) return null;
  return (
    <span className={`pill pill-none ${className}`} title={`Recruited by ${name}`}>
      {name}
    </span>
  );
}
