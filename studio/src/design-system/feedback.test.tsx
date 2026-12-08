import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { LoadingRegion, PosterCardSkeleton, Skeleton } from "./Skeleton";
import { EmptyState, ErrorState } from "./StatePanel";
import { ToastRegion } from "./Toast";
import { toast, toastQueue } from "./toast-queue";

describe("ErrorState", () => {
  it("explains the failure, shows the problem code and offers a retry", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    const { container } = render(
      <ErrorState
        title="The library could not be loaded"
        description="The server did not answer in time."
        code="upstream_timeout"
        onRetry={onRetry}
      />,
    );
    expect(screen.getByRole("heading", { name: "The library could not be loaded" })).toBeVisible();
    expect(screen.getByText("Error code: upstream_timeout")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await expectNoAxeViolations(container);
  });

  it("announces itself when asked to", () => {
    render(<ErrorState announce />);
    expect(screen.getByRole("alert")).toHaveTextContent("Something went wrong");
  });
});

describe("EmptyState", () => {
  it("names the empty view and offers the next step", async () => {
    const { container } = render(
      <EmptyState
        title="No libraries yet"
        description="Add a folder to start."
        action={<button type="button">Add library</button>}
        headingLevel={3}
      />,
    );
    expect(screen.getByRole("heading", { level: 3, name: "No libraries yet" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Add library" })).toBeVisible();
    await expectNoAxeViolations(container);
  });
});

describe("Skeletons", () => {
  it("are hidden from assistive technology inside a labelled busy region", async () => {
    const { container } = render(
      <LoadingRegion label="Loading library">
        <PosterCardSkeleton />
        <Skeleton shape="text" className="w-24" />
      </LoadingRegion>,
    );
    const region = screen.getByRole("status");
    expect(region).toHaveAttribute("aria-busy", "true");
    expect(region).toHaveTextContent("Loading library");
    for (const block of region.querySelectorAll(".skeleton-surface")) {
      expect(block.closest("[aria-hidden='true']")).not.toBeNull();
    }
    await expectNoAxeViolations(container);
  });
});

describe("Toasts", () => {
  afterEach(() => {
    act(() => {
      toastQueue.clear();
    });
  });

  it("show queued messages in a labelled region and can be dismissed", async () => {
    const user = userEvent.setup();
    render(<ToastRegion />);

    act(() => {
      toast.success("Settings saved", "Restart not needed.");
    });

    const region = await screen.findByRole("region", { name: "Notifications" });
    const item = within(region).getByRole("alertdialog");
    expect(item).toHaveTextContent("Settings saved");
    expect(item).toHaveTextContent("Restart not needed.");

    await user.click(within(region).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Settings saved")).not.toBeInTheDocument();
  });

  it("keeps errors until dismissed and times out the others", () => {
    act(() => {
      toast.error("Could not reach the server");
      toast.show("Scan queued");
    });
    const [scan, error] = toastQueue.visibleToasts;
    expect(scan?.content.title).toBe("Scan queued");
    expect(scan?.timeout).toBeGreaterThanOrEqual(5000);
    expect(error?.content.title).toBe("Could not reach the server");
    expect(error?.timeout).toBeUndefined();
  });
});
