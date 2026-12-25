import Link from "next/link";
import { BrandLockup } from "@/components/brand";

const LINKS = [
  { key: "compliance", label: "Compliance", href: "/status" },
  { key: "recipe-issues", label: "Recipe Issues", href: "/status/recipe-issues" },
] as const;

export function StatusNav({ active }: { active: (typeof LINKS)[number]["key"] }) {
  return (
    <header className="border-b bg-card">
      <nav className="flex h-[60px] items-center gap-6 px-4 sm:px-8">
        <BrandLockup className="h-12" />
        <div className="flex items-center gap-1">
          {LINKS.map((link) => {
            const isActive = link.key === active;
            return (
              <Link
                key={link.key}
                href={link.href}
                aria-current={isActive ? "page" : undefined}
                className={`inline-flex h-10 items-center rounded-xl px-3.5 text-[15px] font-medium transition-colors ${
                  isActive
                    ? "bg-accent font-semibold text-accent-foreground"
                    : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                }`}
              >
                {link.label}
              </Link>
            );
          })}
        </div>
      </nav>
    </header>
  );
}
