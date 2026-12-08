import { UNSTABLE_ToastQueue as ToastQueue } from "react-aria-components";

export type ToastTone = "neutral" | "success" | "danger";

export interface ToastContent {
  title: string;
  description?: string;
  tone: ToastTone;
}

/** Application-wide toast queue rendered by `<ToastRegion />` in the root layout. */
export const toastQueue = new ToastQueue<ToastContent>({ maxVisibleToasts: 3 });

/** Default display time. Errors stay until dismissed so they cannot be missed. */
const TIMEOUT_MS = 6000;

export const toast = {
  show(title: string, description?: string): string {
    return toastQueue.add(content(title, description, "neutral"), { timeout: TIMEOUT_MS });
  },
  success(title: string, description?: string): string {
    return toastQueue.add(content(title, description, "success"), { timeout: TIMEOUT_MS });
  },
  error(title: string, description?: string): string {
    return toastQueue.add(content(title, description, "danger"));
  },
  dismiss(key: string): void {
    toastQueue.close(key);
  },
};

function content(title: string, description: string | undefined, tone: ToastTone): ToastContent {
  return description === undefined ? { title, tone } : { title, description, tone };
}
