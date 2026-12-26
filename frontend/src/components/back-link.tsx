import { ArrowLeft } from "lucide-react";
import Link from "next/link";

import { cn } from "@/lib/utils";

/** The way back to the page a link came from (its ?returnTo=, already checked
 * by permittedAppPath), above a page's header. A 44px target: on the shed
 * tablet it is the only way back to the duty board (duties-06). */
export function BackLink({
  href,
  label,
  className,
}: {
  href: string;
  label: string;
  className?: string;
}) {
  return (
    <Link
      href={href}
      data-testid="back-link"
      className={cn(
        "mb-2 inline-flex min-h-11 items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground",
        className,
      )}
    >
      <ArrowLeft aria-hidden="true" className="size-4" />
      {label}
    </Link>
  );
}
