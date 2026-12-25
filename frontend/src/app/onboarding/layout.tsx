import { BrandLockup } from "@/components/brand";

export const metadata = { title: "Onboarding" };

export default function OnboardingLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div className="min-h-screen bg-muted/40 flex items-start justify-center px-4 py-12">
      <div className="w-full max-w-2xl">
        <div className="mb-8 flex justify-center">
          <BrandLockup className="h-16" />
        </div>
        {children}
      </div>
    </div>
  );
}
