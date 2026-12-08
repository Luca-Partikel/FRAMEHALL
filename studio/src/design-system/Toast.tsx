import { CircleAlert, CircleCheck, Info, X } from "lucide-react";
import {
  Button,
  Text,
  UNSTABLE_Toast as AriaToast,
  UNSTABLE_ToastContent as AriaToastContent,
  UNSTABLE_ToastRegion as AriaToastRegion,
} from "react-aria-components";
import { useTranslation } from "react-i18next";

import { cx } from "./cx";
import { toastQueue, type ToastTone } from "./toast-queue";

const icons: Record<ToastTone, typeof Info> = {
  neutral: Info,
  success: CircleCheck,
  danger: CircleAlert,
};

const iconTones: Record<ToastTone, string> = {
  neutral: "text-fg-muted",
  success: "text-success",
  danger: "text-danger",
};

/**
 * Renders queued toasts at the bottom of the viewport. Mount once in the root layout and
 * add toasts with `toast.show()`, `toast.success()` or `toast.error()`. The region is a
 * landmark: F6 moves focus into it.
 */
export function ToastRegion() {
  const { t } = useTranslation();
  return (
    <AriaToastRegion
      queue={toastQueue}
      aria-label={t("app.notifications")}
      className="fixed inset-x-4 bottom-4 z-(--z-toast) flex flex-col-reverse items-center gap-3 rounded-lg focus-ring sm:inset-x-auto sm:right-6 sm:bottom-6 sm:items-end"
    >
      {({ toast }) => {
        const Icon = icons[toast.content.tone];
        return (
          <AriaToast
            toast={toast}
            className="flex w-full max-w-sm items-start gap-3 rounded-lg bg-surface-overlay p-4 shadow-3 ring-1 ring-line focus-ring ring-inset motion-safe:animate-toast-in"
          >
            <Icon
              aria-hidden="true"
              className={cx("mt-0.5 size-5 shrink-0", iconTones[toast.content.tone])}
            />
            <AriaToastContent className="flex min-w-0 flex-1 flex-col gap-0.5">
              <Text slot="title" className="text-body font-medium text-fg">
                {toast.content.title}
              </Text>
              {toast.content.description && (
                <Text slot="description" className="text-body-sm text-fg-muted">
                  {toast.content.description}
                </Text>
              )}
            </AriaToastContent>
            <Button
              slot="close"
              aria-label={t("common.dismiss")}
              className="-mt-1 -mr-1 grid size-8 shrink-0 place-items-center rounded-sm text-fg-muted focus-ring hover:bg-fill-hover hover:text-fg"
            >
              <X aria-hidden="true" className="size-4" />
            </Button>
          </AriaToast>
        );
      }}
    </AriaToastRegion>
  );
}
