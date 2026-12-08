import { X } from "lucide-react";
import { type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  Dialog as AriaDialog,
  Heading,
  Modal,
  ModalOverlay,
  type ModalOverlayProps,
} from "react-aria-components";

import { IconButton } from "./Button";

export interface SheetProps extends Omit<ModalOverlayProps, "className" | "children"> {
  /** Accessible title; shown in the sheet header. */
  title: string;
  children: ReactNode | ((close: () => void) => ReactNode);
}

/** A panel that slides in from the start edge: navigation and filters on small screens. */
export function Sheet({ title, children, ...overlayProps }: SheetProps) {
  const { t } = useTranslation();
  return (
    <ModalOverlay
      {...overlayProps}
      isDismissable
      className="fixed inset-0 z-(--z-overlay) bg-scrim data-entering:animate-fade-in data-exiting:animate-fade-out"
    >
      <Modal className="fixed inset-y-0 left-0 flex w-[min(20rem,85vw)] flex-col bg-surface shadow-3 outline-none data-entering:animate-sheet-in data-exiting:animate-sheet-out">
        <AriaDialog className="flex min-h-0 flex-1 flex-col outline-none">
          {({ close }) => (
            <>
              <div className="flex h-(--layout-topbar) items-center justify-between gap-4 border-b border-line px-4">
                <Heading slot="title" className="text-body font-semibold text-fg">
                  {title}
                </Heading>
                <IconButton
                  aria-label={t("common.close")}
                  onPress={close}
                  icon={<X aria-hidden="true" />}
                />
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto">
                {typeof children === "function" ? children(close) : children}
              </div>
            </>
          )}
        </AriaDialog>
      </Modal>
    </ModalOverlay>
  );
}
