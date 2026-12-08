import { CircleAlert, Inbox, RotateCw } from "lucide-react";
import { type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "./Button";
import { cx } from "./cx";

interface StatePanelProps {
  icon: ReactNode;
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  /** Extra line under the description, e.g. an error code. */
  detail?: ReactNode;
  tone: "neutral" | "danger";
  role?: "alert" | undefined;
  headingLevel: 2 | 3 | 4;
  className?: string | undefined;
}

function StatePanel({
  icon,
  title,
  description,
  actions,
  detail,
  tone,
  role,
  headingLevel,
  className,
}: StatePanelProps) {
  const Heading = headingLevel === 2 ? "h2" : headingLevel === 3 ? "h3" : "h4";
  return (
    <div
      role={role}
      className={cx(
        "flex items-start gap-4 rounded-lg px-5 py-6 sm:px-6",
        tone === "danger" ? "bg-danger-subtle" : "bg-surface",
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cx(
          "mt-0.5 shrink-0 [&_svg]:size-5",
          tone === "danger" ? "text-danger" : "text-fg-muted",
        )}
      >
        {icon}
      </span>
      <div className="min-w-0 flex-1">
        <Heading className="text-title-3 font-semibold text-fg">{title}</Heading>
        {description && (
          <div className="mt-1 max-w-prose text-body text-fg-muted">{description}</div>
        )}
        {detail && <div className="mt-3 font-mono text-caption text-fg-subtle">{detail}</div>}
        {actions && <div className="mt-5 flex flex-wrap gap-3">{actions}</div>}
      </div>
    </div>
  );
}

export interface ErrorStateProps {
  title?: string;
  /** Human explanation; for API errors use the problem `detail` or a mapped message, never raw output. */
  description?: ReactNode;
  /** Stable problem `code` from Core, shown for support. */
  code?: string;
  /** Offers a retry button when provided. */
  onRetry?: () => void;
  retryLabel?: string;
  /** A retry is in progress: the button shows a spinner and ignores presses. */
  retrying?: boolean;
  /** Announce the error immediately (for errors that appear after an action). */
  announce?: boolean;
  headingLevel?: 2 | 3 | 4;
  className?: string;
}

/** Explains that something failed and what the user can do about it. */
export function ErrorState({
  title,
  description,
  code,
  onRetry,
  retryLabel,
  retrying = false,
  announce = false,
  headingLevel = 2,
  className,
}: ErrorStateProps) {
  const { t } = useTranslation();
  return (
    <StatePanel
      tone="danger"
      icon={<CircleAlert />}
      title={title ?? t("errors.unexpected.title")}
      description={description}
      detail={code && t("fields.errorCode", { code })}
      role={announce ? "alert" : undefined}
      headingLevel={headingLevel}
      className={className}
      actions={
        onRetry && (
          <Button
            variant="secondary"
            icon={<RotateCw aria-hidden="true" />}
            onPress={onRetry}
            isPending={retrying}
            pendingLabel={t("common.tryingAgain")}
          >
            {retryLabel ?? t("common.tryAgain")}
          </Button>
        )
      }
    />
  );
}

export interface EmptyStateProps {
  title: string;
  description?: ReactNode;
  icon?: ReactNode;
  /** The next step, e.g. a button to add the first library. */
  action?: ReactNode;
  headingLevel?: 2 | 3 | 4;
  className?: string;
}

/** Shown when a view has nothing to display yet. Always says why and offers the next step. */
export function EmptyState({
  title,
  description,
  icon = <Inbox />,
  action,
  headingLevel = 2,
  className,
}: EmptyStateProps) {
  return (
    <StatePanel
      tone="neutral"
      icon={icon}
      title={title}
      description={description}
      actions={action}
      headingLevel={headingLevel}
      className={className}
    />
  );
}
