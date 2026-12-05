"use client"

import * as React from "react"
import { ArrowDown, ArrowDownUp, ArrowUp } from "lucide-react"

import { DataTableLabelContext } from "@/components/data-table-label-context"
import { cn } from "@/lib/utils"

function Table({ className, ...props }: React.ComponentProps<"table">) {
  const cardTitleId = React.useContext(DataTableLabelContext)
  const labelledBy = props["aria-labelledby"] ?? (props["aria-label"] ? undefined : cardTitleId)
  return (
    <div
      data-slot="table-container"
      className="relative w-full overflow-x-auto rounded-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
      tabIndex={0}
    >
      <table
        data-slot="table"
        className={cn("table-numeric w-full caption-bottom text-sm", className)}
        {...props}
        aria-labelledby={labelledBy}
      />
    </div>
  )
}

function TableHeader({ className, ...props }: React.ComponentProps<"thead">) {
  return (
    <thead
      data-slot="table-header"
      className={cn("[&_tr]:border-b", className)}
      {...props}
    />
  )
}

function TableBody({ className, ...props }: React.ComponentProps<"tbody">) {
  return (
    <tbody
      data-slot="table-body"
      className={cn("[&_tr:last-child]:border-0", className)}
      {...props}
    />
  )
}

function TableFooter({ className, ...props }: React.ComponentProps<"tfoot">) {
  return (
    <tfoot
      data-slot="table-footer"
      className={cn(
        "border-t bg-muted/50 font-medium [&>tr]:last:border-b-0",
        className
      )}
      {...props}
    />
  )
}

function TableRow({ className, ...props }: React.ComponentProps<"tr">) {
  return (
    <tr
      data-slot="table-row"
      className={cn(
        "border-b transition-colors hover:bg-muted/50 has-aria-expanded:bg-muted/50 data-[state=selected]:bg-muted",
        className
      )}
      {...props}
    />
  )
}

function TableHead({ className, ...props }: React.ComponentProps<"th">) {
  return (
    <th
      data-slot="table-head"
      className={cn(
        "h-11 px-2 text-left align-middle font-medium whitespace-nowrap text-muted-foreground [&:has([role=checkbox])]:pr-0",
        className
      )}
      {...props}
    />
  )
}

function TableCell({ className, ...props }: React.ComponentProps<"td">) {
  return (
    <td
      data-slot="table-cell"
      className={cn(
        "p-2 align-middle whitespace-nowrap [&:has([role=checkbox])]:pr-0",
        className
      )}
      {...props}
    />
  )
}

function TableCaption({
  className,
  ...props
}: React.ComponentProps<"caption">) {
  return (
    <caption
      data-slot="table-caption"
      className={cn("mt-4 text-sm text-muted-foreground", className)}
      {...props}
    />
  )
}

export type SortDirection = "asc" | "desc"

/**
 * A TableHead that sorts its column. Renders a full-width button with the
 * proper aria-sort on the surrounding th; pass the active direction from the
 * page's sort state. Clicking cycles asc → desc → unsorted, so the
 * endpoints' default recency order stays reachable.
 *
 * `disabled` stands the sort down when it would mislead (ui-bug-06: a
 * browser-side sort over one page of a longer list ranks that page only).
 * The button stays focusable so a screen reader still finds it and hears
 * why: it carries aria-disabled, ignores clicks, renders the neutral icon
 * and is described by `disabledReasonId`, the element that says what to do.
 */
function SortableTableHead({
  column,
  label,
  direction,
  onSort,
  disabled = false,
  disabledReasonId,
  className,
  ...props
}: {
  /** Stable key the page uses to identify the column. */
  column: string
  label: React.ReactNode
  /** Current direction for THIS column; omit/null when another column (or no
   * column) is active — renders the neutral two-arrow icon. */
  direction?: SortDirection | null
  onSort: (column: string) => void
  /** The sort cannot run right now; clicks are ignored. */
  disabled?: boolean
  /** id of the visible text that explains why the sort is off. */
  disabledReasonId?: string
} & React.ComponentProps<"th">) {
  const shown = disabled ? null : direction
  const ariaSort = shown === "asc" ? "ascending" : shown === "desc" ? "descending" : "none"
  const Icon = shown === "asc" ? ArrowUp : shown === "desc" ? ArrowDown : ArrowDownUp
  return (
    <TableHead
      aria-sort={ariaSort}
      className={cn("[&>button]:focus-visible:ring-[3px] [&>button]:focus-visible:ring-ring/50 [&>button]:focus-visible:outline-none", className)}
      {...props}
    >
      <button
        type="button"
        aria-disabled={disabled ? true : undefined}
        aria-describedby={disabled ? disabledReasonId : undefined}
        onClick={() => {
          if (!disabled) onSort(column)
        }}
        className={cn(
          "inline-flex h-9 items-center gap-1 rounded text-left font-medium text-inherit transition-colors",
          disabled ? "cursor-not-allowed opacity-60" : "hover:text-foreground",
        )}
      >
        {label}
        <Icon aria-hidden="true" className="size-3.5 opacity-60" />
      </button>
    </TableHead>
  )
}

export {
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableHead,
  TableRow,
  TableCell,
  TableCaption,
  SortableTableHead,
}
