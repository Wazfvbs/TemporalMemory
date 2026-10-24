import React from "react";
import { createRoot } from "react-dom/client";
import OnlineApp from "./OnlineApp";
import "@xyflow/react/dist/style.css";
import "./style.css";
import "./online.css";

const App = new URLSearchParams(location.search).get("demo") === "1"
  ? React.lazy(() => import("./DemoApp")) : OnlineApp;
createRoot(document.getElementById("root")!).render(
  <React.StrictMode><React.Suspense fallback={<p>正在打开工作台…</p>}><App /></React.Suspense></React.StrictMode>,
);
