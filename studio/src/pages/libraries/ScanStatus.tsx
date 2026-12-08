import { useTranslation } from "react-i18next";

import type { Library } from "../../api/libraries";
import { Badge } from "../../design-system/Badge";
import { useFormat } from "../../i18n/format";

/** A short label while a scan waits, runs or failed; nothing when all is well. */
export function ScanBadge({ library }: { library: Library }) {
  const { t } = useTranslation();
  switch (library.scan.state) {
    case "queued":
      return <Badge tone="info">{t("libraries.scan.queuedShort")}</Badge>;
    case "running":
      return <Badge tone="info">{t("libraries.scan.runningShort")}</Badge>;
    case "failed":
      return <Badge tone="warning">{t("libraries.scan.failedShort")}</Badge>;
    case "idle":
      return null;
  }
}

/** One sentence on the library's scan, for its page. Announced when it changes. */
export function ScanSummary({ library }: { library: Library }) {
  const { t } = useTranslation();
  const format = useFormat();
  const { scan } = library;
  let text: string;
  switch (scan.state) {
    case "queued":
      text = t("libraries.scan.queued");
      break;
    case "running":
      text = scan.started_at
        ? t("libraries.scan.runningSince", { time: format.time(new Date(scan.started_at)) })
        : t("libraries.scan.running");
      break;
    case "failed":
      text = t("libraries.scan.failed", { code: scan.error ?? "unknown" });
      break;
    case "idle":
      text = scan.finished_at
        ? t("libraries.scan.finished", { time: format.dateTime(scan.finished_at) })
        : t("libraries.scan.never");
      break;
  }
  return (
    <p role="status" className="text-body text-fg-muted">
      {text}
    </p>
  );
}
