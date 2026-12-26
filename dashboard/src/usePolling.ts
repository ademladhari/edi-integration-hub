import { useCallback, useEffect, useState } from "react";

import { ApiError } from "./api";

interface Result<T> {
  key: string;
  data?: T;
  error?: string;
}

/**
 * Loads something, and again every few seconds while the page is visible.
 *
 * The old data stays on the screen if a repeat fails, together with the error. `key` names what is
 * loaded: when it changes, the old data no longer belongs there and is dropped.
 */
export function usePolling<T>(key: string, load: () => Promise<T>, seconds = 3) {
  const [result, setResult] = useState<Result<T>>({ key });
  const [round, setRound] = useState(0);

  useEffect(() => {
    let current = true;
    let timer: number | undefined;

    async function run() {
      if (!document.hidden) {
        try {
          const data = await load();
          if (current) setResult({ key, data });
        } catch (problem) {
          const error = problem instanceof ApiError ? problem.message : String(problem);
          if (current) setResult((old) => ({ key, data: old.key === key ? old.data : undefined, error }));
        }
      }
      if (current) timer = window.setTimeout(run, seconds * 1000);
    }

    void run();
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
    // `load` is a new function on every render, and `key` says when it means something else.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, seconds, round]);

  const reload = useCallback(() => setRound((n) => n + 1), []);
  const fits = result.key === key;
  return { data: fits ? result.data : undefined, error: fits ? result.error : undefined, reload };
}
