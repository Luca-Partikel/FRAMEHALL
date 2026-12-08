import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach } from "vitest";

import { installMatchMedia, setViewport } from "./media";

installMatchMedia();

beforeEach(() => {
  setViewport("desktop");
});

afterEach(() => {
  cleanup();
});
