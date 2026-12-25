// Who enrolled a participant. Shown to admins, who see everyone's participants.
export function RecruitedBy({ name, className = "" }: { name?: string | null; className?: string }) {
  if (!name) return null;
  return (
    <span className={`pill pill-none ${className}`} title={`Recruited by ${name}`}>
      {name}
    </span>
  );
}
