/** Readable projections of saved fields. No inferred status or rewritten values. */
export function ArtifactSummary({ value }: { value: unknown }) {
  const records = Array.isArray(value) ? value : value ? [value] : [];
  return (
    <div className="artifact-summaries">
      {records.map((item, index) => {
        if (!item || typeof item !== "object") return null;
        const fact =
          item.memory || item.candidate || item.request?.candidate || item.fact;
        const outcome =
          item.outcome?.event || (item.event?.action ? item.event : null);
        const analysis = item.analysis || item.request?.analysis;
        const resolution = item.resolution;
        const trace = item.trace;
        const ranking = item.retrieval_evidence?.ranking;
        if (!fact && !outcome && !analysis && !resolution && !trace && !ranking)
          return null;
        return (
          <article className="artifact-summary" key={index}>
            <div className="small-label">保存记录 {index + 1}</div>
            {fact && (
              <>
                <h3>
                  {fact.subject} → {fact.object}
                </h3>
                <code>{fact.predicate}</code>
                <dl>
                  <dt>模态</dt>
                  <dd>{fact.modality}</dd>
                  <dt>条件</dt>
                  <dd>{fact.condition ?? item.condition_scope ?? "未说明"}</dd>
                  <dt>有效区间</dt>
                  <dd>
                    {fact.valid_from || "未知"} → {fact.valid_to || "未知"}
                  </dd>
                </dl>
              </>
            )}
            {outcome && (
              <>
                <strong className="action-value">{outcome.action}</strong>
                <p>{outcome.reason}</p>
              </>
            )}
            {analysis && (
              <>
                <div className="summary-tags">
                  <span>意图 {analysis.intent}</span>
                  <span>retain {String(analysis.retain)}</span>
                  <span>uncertain {String(analysis.uncertain)}</span>
                </div>
                {analysis.relations?.map((r: any, j: number) => (
                  <p key={j}>
                    <b>{r.relation}</b>
                    <code>{r.fact_id}</code>
                  </p>
                ))}
                <p>{analysis.evidence_text || "关系证据片段未记录"}</p>
              </>
            )}
            {resolution && (
              <>
                <h3>{resolution.value ?? "UNKNOWN"}</h3>
                <div className="summary-tags">
                  <span>{resolution.status}</span>
                  <span>{resolution.request.mode}</span>
                </div>
                <p>获知截止：{resolution.request.known_as_of}</p>
                {resolution.gaps?.map((g: string) => (
                  <p key={g}>{g}</p>
                ))}
              </>
            )}
            {trace && (
              <>
                <h3>
                  {trace.task} · 第 {trace.attempt} 次
                </h3>
                <div className="summary-tags">
                  <span>{trace.status}</span>
                  <span>
                    {trace.elapsed_ms == null
                      ? "耗时未记录"
                      : `${trace.elapsed_ms.toFixed(1)} ms`}
                  </span>
                </div>
                <dl>
                  <dt>模型</dt>
                  <dd>{trace.model?.model_id}</dd>
                  <dt>Prompt</dt>
                  <dd>{trace.prompt_version}</dd>
                  <dt>输入 Token</dt>
                  <dd>{trace.prompt_tokens ?? "未记录"}</dd>
                  <dt>输出 Token</dt>
                  <dd>{trace.completion_tokens ?? "未记录"}</dd>
                </dl>
                {item.diagnostics?.length > 0 && (
                  <p>{JSON.stringify(item.diagnostics)}</p>
                )}
              </>
            )}
            {ranking && (
              <>
                <p>Embedding 返回 {ranking.length} 个候选</p>
                {ranking.map((r: any) => (
                  <p key={r.fact_id}>
                    <b>相似度 {r.score.toFixed(4)}</b>
                    <code>{r.fact_id}</code>
                  </p>
                ))}
              </>
            )}
          </article>
        );
      })}
    </div>
  );
}
