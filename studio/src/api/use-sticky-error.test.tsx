import { renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useStickyError } from "./use-sticky-error";

interface Outcome {
  error: Error | null;
  data: unknown;
}

const nothing: Outcome = { error: null, data: undefined };

describe("useStickyError", () => {
  it("keeps the last error while a query without data checks again", () => {
    const failure = new Error("unreachable");
    const { result, rerender } = renderHook((outcome: Outcome) => useStickyError(outcome), {
      initialProps: nothing,
    });
    expect(result.current).toBeNull();

    rerender({ error: failure, data: undefined });
    expect(result.current).toBe(failure);

    // TanStack Query drops the error when the re-check starts.
    rerender({ error: null, data: undefined });
    expect(result.current).toBe(failure);

    rerender({ error: null, data: { ok: true } });
    expect(result.current).toBeNull();

    rerender({ error: null, data: undefined });
    expect(result.current).toBeNull();
  });

  it("always reports a newer error", () => {
    const first = new Error("first");
    const second = new Error("second");
    const { result, rerender } = renderHook((outcome: Outcome) => useStickyError(outcome), {
      initialProps: { ...nothing, error: first },
    });
    rerender({ error: second, data: { stale: true } });
    expect(result.current).toBe(second);
  });
});
