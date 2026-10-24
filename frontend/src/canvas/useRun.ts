import { useEffect, useState } from "react";
import { api, mergeEvents, terminal, type Run, type Event } from "./api";

export function useRun(id: string | null) {
  const [run, setRun] = useState<Run | null>(null), [events, setEvents] = useState<Event[]>([]);
  const [connection, setConnection] = useState("未选择运行");
  useEffect(() => {
    let disposed = false, stream: EventSource | null = null, finished = false;
    setRun(null); setEvents([]);
    if (!id) { setConnection("未选择运行"); return; }
    setConnection("正在读取运行");
    const load = async () => {
      try {
        const value = await api<Run>("/runs/" + id);
        if (disposed) return;
        setRun(value); setEvents(old => mergeEvents(old, value.events || []));
        if (terminal(value.status)) {
          finished = true; stream?.close(); setConnection("已保存的运行记录");
        }
      } catch {
        if (!disposed) setConnection("连接中断 · 正在恢复原运行");
      }
    };
    void load().then(() => {
      if (disposed || finished) return;
      stream = new EventSource("/api/runs/" + id + "/events");
      stream.onopen = () => { if (!disposed) setConnection("实时事件已连接"); };
      stream.addEventListener("stage", event => {
        if (disposed) return;
        try {
          const data = JSON.parse((event as MessageEvent).data) as Event;
          if (data.run_id !== id) return;
          setEvents(old => mergeEvents(old, [data]));
          if (data.stage === "run") {
            setRun(old => old ? {...old, status: data.status} : old);
            if (terminal(data.status)) void load();
          }
        } catch { setConnection("事件格式异常 · 读取已保存记录"); void load(); }
      });
      stream.addEventListener("end", () => { stream?.close(); void load(); });
      stream.onerror = () => { if (!disposed && !finished) setConnection("正在按事件序号重连 · 不重新提交"); };
    });
    // Read-only fallback covers a lost terminal event and a server restart.
    const timer = setInterval(() => { if (!finished) void load(); }, 3000);
    return () => { disposed = true; clearInterval(timer); stream?.close(); };
  }, [id]);
  return {run, events, connection};
}
