export const metadata = { title: "Onboarding" };

export default function OnboardingLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <div className="onboarding flex min-h-screen flex-col">{children}</div>;
}
