import { useCallback, useEffect, useRef, useState } from 'react';
import { listWindowsTasks } from './windows';
import type { TaskView } from './tasks';

// One owner for the real list; selection and approval render the same snapshots.
export function useWindowsTaskHistory(connected: boolean) {
  const [tasks, setTasks] = useState<TaskView[]>([]);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState('');
  const alive = useRef(false);
  const online = useRef(false);
  const epoch = useRef(0);
  const revision = useRef(0);
  const pending = useRef<number | null>(null);

  const refresh = useCallback(async () => {
    if (!alive.current || !online.current || pending.current !== null) return;
    const request = ++revision.current;
    const connection = epoch.current;
    pending.current = request;
    setLoading(true);
    setError('');
    try {
      const rows = await listWindowsTasks();
      if (!alive.current || !online.current || connection !== epoch.current || request !== revision.current) return;
      setTasks(rows.slice(0, 20));
      setLoaded(true);
      setStale(false);
    } catch {
      if (alive.current && connection === epoch.current && request === revision.current) {
        setStale(true);
        setError('Görev geçmişi yenilenemedi. Gösterilen bilgiler güncel olmayabilir.');
      }
    } finally {
      if (alive.current && request === revision.current) {
        pending.current = null;
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    online.current = connected;
    ++epoch.current;
    ++revision.current;
    pending.current = null;
    setLoading(false);
    if (!connected) setStale(true);
    // StrictMode's discarded effect must not send another history request.
    let stopped = false;
    if (connected) queueMicrotask(() => { if (!stopped) void refresh(); });
    return () => {
      stopped = true;
      alive.current = false;
      online.current = false;
      ++epoch.current;
      ++revision.current;
      pending.current = null;
    };
  }, [connected, refresh]);

  const beginUpdate = useCallback(() => {
    const connection = epoch.current;
    const needsRefresh = pending.current !== null;
    ++revision.current; // Invalidate any list response predating this mutation.
    if (pending.current !== null) setStale(true);
    pending.current = null;
    setLoading(false);
    return (task: TaskView) => {
      if (!alive.current || !online.current || connection !== epoch.current) return;
      setTasks(old => {
        const index = old.findIndex(t => t.action.task_id === task.action.task_id);
        if (index < 0) return [task, ...old].slice(0, 20);
        return old.map((t, i) => i === index ? task : t);
      });
      if (needsRefresh) setStale(true);
    };
  }, []);

  const markStale = useCallback(() => setStale(true), []);
  const invalidate = useCallback(() => {
    ++revision.current;
    pending.current=null;
    setLoading(false);
    setStale(true);
  }, []);
  return { tasks, loading, loaded, stale, error, refresh, beginUpdate, markStale, invalidate };
}
