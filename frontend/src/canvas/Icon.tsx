import type { CSSProperties } from "react";
export function Icon({ name, size = 18, style }: { name: string; size?: number; style?: CSSProperties }) {
  const paths: Record<string, string> = {
    spark: "m12 3 2.3 6.7L21 12l-6.7 2.3L12 21l-2.3-6.7L3 12l6.7-2.3Z",
    space: "M4 5h6v6H4zM14 3h6v6h-6zM5 15h6v6H5zM15 13h6v6h-6z",
    time: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18m0 4v5l3 2",
    graph:
      "M9 6h6M6 9v6m12-6v6M9 18h6M9 8l6 8M6 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6m12 0a3 3 0 1 0 0 6 3 3 0 0 0 0-6M6 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6m12 0a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
    settings: "M4 7h16M4 17h16M9 4v6m6 4v6",
    chevron: "m8 10 4 4 4-4",
    plus: "M12 5v14M5 12h14",
    minus: "M5 12h14",
    focus: "M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5M9 12h6m-3-3v6",
    arrow: "M5 12h14m-6-6 6 6-6 6",
    send: "m5 12 7-7 7 7m-7-7v14",
    close: "m6 6 12 12M6 18 18 6",
    search: "M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14m5 12 6 6",
    pin: "M12 21s7-7 7-12a7 7 0 0 0-14 0c0 5 7 12 7 12m0-15a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
    code: "m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18",
    book: "M12 5v16M3 3l9 2 9-2v16l-9 2-9-2Z",
    flag: "M5 21V3m0 1c5-4 9 4 14 0v10c-5 4-9-4-14 0",
    check: "m5 12 4 4L19 6",
    question: "M9 7a3 3 0 1 1 5 2c-1 1-2 1-2 4m0 4v.1M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20",
    source: "M8 4H5v17h14V4h-3M9 2h6v5H9zM8 12h8m-8 4h6",
    pause: "M8 5v14M16 5v14",
    play: "m8 4 12 8-12 8Z",
    reset: "M3 10a9 9 0 1 1 2 8M3 4v6h6",
    download: "M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5",
    eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12m10-3a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
  };
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      style={style}
    >
      <path d={paths[name] || paths.spark} />
    </svg>
  );
}
