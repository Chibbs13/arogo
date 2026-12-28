import { useEffect, useRef } from 'react';

// Repeats a request while `on`, one second after the last one ended, so slow answers never pile up.
export default function usePolling(on: boolean, load: () => Promise<unknown>) {
  const latest = useRef(load);
  useEffect(() => { latest.current = load; });
  useEffect(() => {
    if (!on) return;
    let timer = 0, stopped = false;
    const wait = () => { timer = window.setTimeout(() => {
      void latest.current().catch(() => undefined).finally(() => { if (!stopped) wait(); });
    }, 1000); };
    wait();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [on]);
}
