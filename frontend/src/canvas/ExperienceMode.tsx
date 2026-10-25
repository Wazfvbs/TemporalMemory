export type Experience = "demo" | "scenarios" | "live";

export function ExperienceMode({value, disabled = false}: {value: Experience; disabled?: boolean}) {
  return <select className="experience-mode" aria-label="体验模式" value={value} disabled={disabled}
    onChange={e => {location.href = "/?app=" + e.target.value;}}>
    <option value="demo">模拟数据</option>
    <option value="scenarios">S1–S7 对话</option>
    <option value="live">真实模型</option>
  </select>;
}
