import {useCallback, useEffect, useRef, useState} from 'react';
import type {MessageCreate, QueryCreate, RunEvent, CurrentRunResponse, LegacyRunResponse} from './next-contracts';
import {cancelQueuedRun, currentRun, decodeEvent, errorText, mergeRunEvents, NextApiError, readRun, submitRun, terminalRun, type SavedRun} from './nextApi';

type Operation = {sessionId: string} & (
  {kind: 'write'; body: MessageCreate} | {kind: 'query'; body: QueryCreate}
);
type Pending = Operation & {requestKey: string; runId: string | null};
const storageKey = 'temporalmemory-next-operation-v1';

function savedOperation(): Pending | null {
  try {
    const value = JSON.parse(localStorage.getItem(storageKey) || 'null') as Pending | null;
    return value && typeof value.requestKey === 'string' && typeof value.sessionId === 'string' &&
      ['write', 'query'].includes(value.kind) && value.body ? value : null;
  } catch { return null; }
}

function locationFor(sessionId: string, runId: string | null, requestKey?: string) {
  const url = new URL(location.href);
  url.searchParams.set('backend', 'next'); url.searchParams.set('session', sessionId);
  if (runId) url.searchParams.set('run', runId); else url.searchParams.delete('run');
  if (requestKey) url.searchParams.set('request', requestKey); else url.searchParams.delete('request');
  history.replaceState(null, '', url);
}

export function useNextRun() {
  const [initial] = useState(() => {
    const stored = savedOperation(), params = new URLSearchParams(location.search);
    const urlRun = params.get('run');
    const urlRequest = params.get('request');
    const pending = (urlRun && stored?.runId !== urlRun) ||
      (urlRequest && stored?.requestKey !== urlRequest) ? null : stored;
    return {pending, runId: urlRun || pending?.runId || '',
      sessionId: params.get('session') || pending?.sessionId || 'workbench-next'};
  });
  const [pending, setPending] = useState<Pending | null>(initial.pending);
  const pendingRef = useRef(pending);
  const [runId, setRunId] = useState(initial.runId);
  const [run, setRun] = useState<CurrentRunResponse | null>(null);
  const [legacyRun, setLegacyRun] = useState<LegacyRunResponse | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);
  const [connection, setConnection] = useState(initial.runId ? '正在恢复保存的运行' : '尚未提交');
  const [error, setError] = useState('');
  const [unavailable, setUnavailable] = useState(false);

  const rememberPending = useCallback((value: Pending) => {
    localStorage.setItem(storageKey, JSON.stringify(value));
    pendingRef.current = value; setPending(value);
  }, []);

  const receive = useCallback((value: SavedRun) => {
    setRunId(value.run_id); setError('');
    const operation = pendingRef.current;
    if (operation && (!operation.runId || operation.runId === value.run_id)) {
      rememberPending({...operation, runId: value.run_id});
    }
    locationFor(value.session_id, value.run_id, operation?.requestKey);
    if (!currentRun(value)) {
      setLegacyRun(value); setRun(null); setEvents([]);
      setConnection('旧协议运行 · 只读归档'); return;
    }
    setLegacyRun(null); setRun(value);
    setEvents(old => mergeRunEvents(old, value.events));
    setConnection(terminalRun(value.run_state) ? '已读取保存的运行结果' : '运行中 · 正在接收事件');
  }, [rememberPending]);

  useEffect(() => {
    if (!runId) return;
    setUnavailable(false);
    let active = true, finished = false, loading = false;
    let stream: EventSource | null = null;
    const controller = new AbortController();
    async function load() {
      if (!active || loading || finished) return;
      loading = true;
      try {
        const value = await readRun(runId, controller.signal);
        if (!active) return;
        receive(value);
        finished = !currentRun(value) || terminalRun(value.run_state);
        if (finished) { stream?.close(); return; }
        if (!stream) {
          const sequence = currentRun(value) ? value.events.at(-1)?.sequence || 0 : 0;
          stream = new EventSource(`/api/rebuild/runs/${encodeURIComponent(runId)}/events?after=${sequence}`);
          stream.onopen = () => {if (active && !finished) setConnection('实时事件已连接');};
          stream.onmessage = event => {
            if (!active || finished) return;
            try {
              const incoming = decodeEvent(JSON.parse(event.data));
              if (incoming.run_id !== runId) return;
              setEvents(old => mergeRunEvents(old, [incoming]));
              if (incoming.stage === 'cancel' || (incoming.stage === 'run' && incoming.status !== 'started')) void load();
            } catch (cause) {
              setError(errorText(cause)); void load();
            }
          };
          stream.onerror = () => {
            if (active && !finished) setConnection('连接中断 · 按事件序号恢复原运行');
          };
        }
      } catch (cause) {
        if (!active) return;
        setError(errorText(cause));
        if (cause instanceof NextApiError && ((cause.status >= 400 && cause.status < 500) || cause.code === 'unsupported_run_protocol')) {
          finished = true; stream?.close(); setUnavailable(true); setConnection('无法读取此运行');
        } else setConnection('连接中断 · 正在重新读取原运行');
      } finally { loading = false; }
    }
    void load();
    const timer = setInterval(() => void load(), 2000);
    return () => {active = false; clearInterval(timer); controller.abort(); stream?.close();};
  }, [runId, receive]);

  async function send(operation: Pending) {
    if (submittingRef.current) return;
    submittingRef.current = true; setSubmitting(true); setError('');
    try {
      rememberPending(operation);
      locationFor(operation.sessionId, operation.runId, operation.requestKey);
      receive(await submitRun(operation.sessionId, operation.kind, operation.body, operation.requestKey));
    } catch (cause) {
      if (cause instanceof NextApiError && cause.run) receive(cause.run);
      else {
        setError(errorText(cause));
        if (cause instanceof NextApiError && cause.status >= 400 && cause.status < 500) {
          localStorage.removeItem(storageKey); pendingRef.current = null; setPending(null);
          locationFor(operation.sessionId, null);
          setConnection('请求未被受理 · 请修改输入后重新提交');
        } else setConnection('尚未确认提交结果 · 可以使用原请求标识恢复');
      }
    } finally {submittingRef.current = false; setSubmitting(false);}
  }

  async function submit(operation: Operation) {
    if (submittingRef.current || (run && !terminalRun(run.run_state)) || (pending && !pending.runId)) return;
    setRun(null); setLegacyRun(null); setRunId(''); setEvents([]); setUnavailable(false);
    await send({...operation, requestKey: crypto.randomUUID(), runId: null});
  }

  async function recoverSubmission() {
    const operation = pendingRef.current;
    if (!operation) return;
    if (operation.runId) {
      setRunId(operation.runId);
      try {receive(await readRun(operation.runId));} catch (cause) {setError(errorText(cause));}
    } else await send(operation);
  }

  async function cancelQueued() {
    if (run?.run_state !== 'queued') return;
    try {receive(await cancelQueuedRun(run.run_id));}
    catch (cause) {
      if (cause instanceof NextApiError && cause.code === 'run_not_queued') {
        try {receive(await readRun(run.run_id));} catch (readError) {setError(errorText(readError));}
      } else setError(errorText(cause));
    }
  }

  return {run, legacyRun, runId, events, pending, connection, error, submit, recoverSubmission, cancelQueued,
    initialSessionId: initial.sessionId,
    busy: submitting || (!!runId && !run && !legacyRun && !unavailable) || (!!run && !terminalRun(run.run_state)),
    awaitingReceipt: !!pending && !pending.runId};
}
