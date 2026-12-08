import { type ReactNode } from "react";

export interface PageHeaderProps {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}

/** The title block at the top of a screen. Renders the page's only h1. */
export function PageHeader({ title, description, actions }: PageHeaderProps) {
  return (
    <header className="flex flex-col gap-6 pb-10 sm:flex-row sm:items-end sm:justify-between">
      <div className="max-w-3xl">
        <h1 className="font-display text-display-3 text-balance text-fg sm:text-display-2 xl:text-display-1">
          {title}
        </h1>
        {description && (
          <div className="mt-4 max-w-2xl text-body-lg text-pretty text-fg-muted">{description}</div>
        )}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap gap-3">{actions}</div>}
    </header>
  );
}
