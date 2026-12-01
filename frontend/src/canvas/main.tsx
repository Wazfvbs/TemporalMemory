import React from "react";
import { createRoot } from "react-dom/client";
import OnlineApp from "./OnlineApp";
import NextBackendApp from "./NextBackendApp";
import "@xyflow/react/dist/style.css";
import "./style.css";
import "./online.css";

const params = new URLSearchParams(location.search);
const requested = params.get("demo") === "1" ? "demo" : params.get("app");
const experience = requested === "scenarios" || requested === "live" ? requested : "demo";
const DemoApp = React.lazy(() => import("./DemoApp"));
createRoot(document.getElementById("root")!).render(
  <React.StrictMode><React.Suspense fallback={<p>正在打开工作台…</p>}>
    {params.get("backend") === "next" ? <NextBackendApp /> : experience === "demo" ? <DemoApp /> : <OnlineApp experience={experience} />}
  </React.Suspense></React.StrictMode>,
);
