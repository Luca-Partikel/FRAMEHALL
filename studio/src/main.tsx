import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// Before anything renders: the language decides the first words on screen.
import "./i18n";

import { App } from "./app/App";
import "./styles/index.css";

const container = document.getElementById("root");
if (!container) {
  throw new Error("FRAMEHALL Studio: the #root element is missing from index.html.");
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
