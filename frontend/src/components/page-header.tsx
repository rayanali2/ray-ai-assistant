import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="mb-8 flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-2">
        <Link href="/" className="icon-button -ml-3" aria-label="Back to Ray"><ArrowLeft /></Link>
        <h1 className="text-2xl font-semibold [font-stretch:118%]">{title}</h1>
      </div>
      {children}
    </header>
  );
}
