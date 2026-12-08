import { ArrowLeft, MapPinOff } from "lucide-react";

import { usePageTitle } from "../app/use-page-title";
import { LinkButton } from "../design-system/Button";
import { EmptyState } from "../design-system/StatePanel";

export function NotFoundPage() {
  usePageTitle("Page not found");
  return (
    <>
      <h1 className="sr-only">Page not found</h1>
      <EmptyState
        icon={<MapPinOff />}
        title="This page does not exist"
        description="The address may be mistyped, or the page has moved."
        action={
          <LinkButton href="/" variant="secondary" icon={<ArrowLeft aria-hidden="true" />}>
            Go to the overview
          </LinkButton>
        }
        className="mx-auto mt-12 max-w-xl"
      />
    </>
  );
}
