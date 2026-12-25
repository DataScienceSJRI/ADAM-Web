import Image from "next/image";

export default function Loading() {
  return (
    <div className="flex min-h-screen items-center justify-center">
      <div className="rounded-3xl bg-[#0F5132] p-2 shadow-sm">
        <Image src="/brand/adam-animated-on-green.svg" alt="ADAM" width={96} height={96} loading="eager" />
      </div>
    </div>
  );
}
