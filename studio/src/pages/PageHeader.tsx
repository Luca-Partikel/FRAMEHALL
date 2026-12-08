import { type ReactNode } from "react";

export interface PageHeaderProps {
  title: string;
  eyebrow?: string;
  description?: ReactNode;
  actions?: ReactNode;
}

/** The title block at the top of a screen. Renders the page's only h1. */
export function PageHeader({ title, eyebrow, description, actions }: PageHeaderProps) {
  return (
    <header className="flex flex-col gap-6 pb-10 sm:flex-row sm:items-end sm:justify-between">
      <div className="max-w-3xl">
        {eyebrow && <p className="mb-3 eyebrow text-accent">{eyebrow}</p>}
        <h1 className="font-display text-display-3 text-balance text-fg lg:text-display-2">
          {title}
        </h1>
        {description && <div className="mt-3 text-body-lg text-fg-muted">{description}</div>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap gap-3">{actions}</div>}
    </header>
  );
}
