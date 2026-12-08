import { useState } from "react";

import { ApiProblem } from "../../api/problem";

export interface PasswordGate {
  /** Core asked for the password: show the password step. */
  needed: boolean;
  /**
   * Call with a failed request's error. When Core answered `reauthentication_required`, the
   * password step opens, `again` runs once the password is confirmed, and this returns true.
   */
  asks: (error: unknown, again: () => void) => boolean;
  /** The password was confirmed: run the request again. */
  confirmed: () => void;
  cancel: () => void;
}

/**
 * Sensitive changes (PINs, administrator accounts) need the account password entered in
 * this session within the last 10 minutes. Studio asks for it only when Core says so, then
 * repeats the request.
 */
export function usePasswordGate(): PasswordGate {
  const [again, setAgain] = useState<(() => void) | null>(null);
  return {
    needed: again !== null,
    asks: (error, retry) => {
      if (!(error instanceof ApiProblem) || error.code !== "reauthentication_required") {
        return false;
      }
      setAgain(() => retry);
      return true;
    },
    confirmed: () => {
      const retry = again;
      setAgain(null);
      retry?.();
    },
    cancel: () => {
      setAgain(null);
    },
  };
}
