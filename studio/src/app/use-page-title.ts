import { useEffect } from "react";

/** Sets the document title to "<title> · FRAMEHALL Studio". */
export function usePageTitle(title: string): void {
  useEffect(() => {
    document.title = `${title} · FRAMEHALL Studio`;
  }, [title]);
}
