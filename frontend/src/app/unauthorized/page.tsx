import { BrandLockup } from "@/components/brand";

export const metadata = { title: "Access restricted" };

export default function UnauthorizedPage() {
  return (
    <div className="min-h-screen flex items-center justify-center bg-background">
      <div className="text-center space-y-3 max-w-sm px-4">
        <div className="flex justify-center pb-4">
          <BrandLockup className="h-16" />
        </div>
        <p className="text-4xl font-bold">403</p>
        <p className="text-lg font-semibold">Access restricted</p>
        <p className="text-sm text-muted-foreground">
          This web portal is for study coordinators only. Please use the ADAM mobile app to view your meal plan.
        </p>
      </div>
    </div>
  );
}
