import { type NavigateOptions } from "react-router";

// React Aria links accept React Router's navigation options (replace, state, ...).
declare module "react-aria-components" {
  interface RouterConfig {
    routerOptions: NavigateOptions;
  }
}
