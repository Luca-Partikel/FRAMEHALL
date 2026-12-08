import { X } from "lucide-react";
import { type ReactNode, useId } from "react";
import {
  Dialog as AriaDialog,
  Heading,
  Modal,
  ModalOverlay,
  type ModalOverlayProps,
} from "react-aria-components";
import { useTranslation } from "react-i18next";

import { Button, IconButton } from "./Button";
import { cx } from "./cx";

export { DialogTrigger } from "react-aria-components";

const overlay =
  "fixed inset-0 z-(--z-overlay) flex min-h-dvh items-end justify-center bg-scrim p-0 sm:items-center sm:p-6 " +
  "data-entering:animate-fade-in data-exiting:animate-fade-out";

const panel =
  "relative flex max-h-[90dvh] w-full flex-col overflow-hidden rounded-t-xl bg-surface-overlay text-fg shadow-3 outline-none sm:rounded-xl " +
  "data-entering:animate-dialog-in data-exiting:animate-dialog-out";

const sizes = { sm: "sm:max-w-md", md: "sm:max-w-xl", lg: "sm:max-w-3xl" } as const;

export interface DialogProps extends Omit<ModalOverlayProps, "className" | "children"> {
  title: string;
  /** Short supporting text under the title. */
  description?: ReactNode;
  size?: keyof typeof sizes;
  /** Dialog body. A function receives `close`. */
  children: ReactNode | ((close: () => void) => ReactNode);
  /** Footer actions; a function receives `close`. */
  footer?: ReactNode | ((close: () => void) => ReactNode);
}

/**
 * Modal dialog: traps focus, closes on Escape and returns focus to the trigger.
 * Clicking outside closes it unless `isDismissable` is false. Use inside `DialogTrigger`
 * or control it with `isOpen` and `onOpenChange`.
 */
export function Dialog({
  title,
  description,
  size = "md",
  children,
  footer,
  isDismissable = true,
  ...overlayProps
}: DialogProps) {
  const { t } = useTranslation();
  const descriptionId = useId();
  return (
    <ModalOverlay {...overlayProps} isDismissable={isDismissable} className={overlay}>
      <Modal className={cx(panel, sizes[size])}>
        <AriaDialog
          aria-describedby={description ? descriptionId : undefined}
          className="flex min-h-0 flex-col outline-none"
        >
          {({ close }) => (
            <>
              <header className="flex items-start gap-4 px-6 pt-6 pb-4">
                <div className="min-w-0 flex-1">
                  <Heading slot="title" className="text-title-2 font-semibold text-fg">
                    {title}
                  </Heading>
                  {description && (
                    <div id={descriptionId} className="mt-1 text-body text-fg-muted">
                      {description}
                    </div>
                  )}
                </div>
                <IconButton
                  aria-label={t("common.close")}
                  size="sm"
                  onPress={close}
                  className="-mt-1 -mr-2"
                  icon={<X aria-hidden="true" />}
                />
              </header>
              <div className="min-h-0 overflow-y-auto px-6 pb-6 text-body text-fg-muted">
                {typeof children === "function" ? children(close) : children}
              </div>
              {footer && (
                <footer className="flex flex-col-reverse gap-3 border-t border-line bg-surface-raised px-6 py-4 sm:flex-row sm:justify-end">
                  {typeof footer === "function" ? footer(close) : footer}
                </footer>
              )}
            </>
          )}
        </AriaDialog>
      </Modal>
    </ModalOverlay>
  );
}

export interface ConfirmDialogProps extends Omit<ModalOverlayProps, "className" | "children"> {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  /** Destructive confirmations use the danger button and never close on outside clicks. */
  tone?: "default" | "danger";
  onConfirm: () => void;
}

/** A confirmation that needs an explicit answer. Announced as an alert dialog. */
export function ConfirmDialog({
  title,
  children,
  confirmLabel,
  cancelLabel,
  tone = "default",
  onConfirm,
  ...overlayProps
}: ConfirmDialogProps) {
  const { t } = useTranslation();
  return (
    <ModalOverlay {...overlayProps} isDismissable={false} className={overlay}>
      <Modal className={cx(panel, sizes.sm)}>
        <AriaDialog role="alertdialog" className="outline-none">
          {({ close }) => (
            <div className="p-6">
              <Heading slot="title" className="text-title-2 font-semibold text-fg">
                {title}
              </Heading>
              <div className="mt-2 text-body text-fg-muted">{children}</div>
              <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
                {/* The least destructive action takes focus (WAI-ARIA alert dialog pattern). */}
                {/* eslint-disable-next-line jsx-a11y-x/no-autofocus */}
                <Button variant="secondary" onPress={close} autoFocus>
                  {cancelLabel ?? t("common.cancel")}
                </Button>
                <Button
                  variant={tone === "danger" ? "danger" : "primary"}
                  onPress={() => {
                    onConfirm();
                    close();
                  }}
                >
                  {confirmLabel}
                </Button>
              </div>
            </div>
          )}
        </AriaDialog>
      </Modal>
    </ModalOverlay>
  );
}
