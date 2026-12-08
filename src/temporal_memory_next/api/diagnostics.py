"""Read-only observation endpoints and an explicit architecture description."""
import json
import re
from fastapi import HTTPException
from typing import Any
from .diagnostic_schemas import ArchitectureResponse, ObservationsResponse

MODULES = [
    ("A", "应用编排", "组织写入、查询与证据，不重新裁定记忆。"),
    ("S", "语义理解", "抽取、比较、问题理解、候选绑定与回答。"),
    ("R", "候选检索", "召回可见候选并说明覆盖范围。"),
    ("M", "记忆管理", "身份、视图、修订与变化集。"),
    ("T", "时间规则", "时间资格；当前内部调用在证据包中审查，没有独立计时。"),
    ("G", "图谱关联", "投影与有限路径；查询路径在证据包中审查。"),
    ("I", "外部适配", "SQLite、模型传输与运行记录。"),
    ("E", "实验评估", "离线调用公开用例，不进入在线执行链。"),
]

# Connections describe potential dependencies, never claim a recorded execution.
CONNECTIONS = [("A", "S"), ("A", "R"), ("A", "M"), ("A", "T"), ("A", "G"),
               ("A", "I"), ("M", "T"), ("M", "I"), ("G", "T"), ("E", "A")]


def architecture():
    return {"protocol": "next-architecture-v1", "kind": "declared_architecture",
            "modules": [{"id": key, "name": name, "description": desc} for key, name, desc in MODULES],
            "connections": [{"source": a, "target": b} for a, b in CONNECTIONS]}


def kedro_data():
    nodes = [{"id": key, "name": f"{key} · {name}", "full_name": desc, "type": "task",
              "tags": [], "pipelines": ["__default__"], "modular_pipelines": [], "parameters": {}}
             for key, name, desc in MODULES]
    edges = []
    for a, b in CONNECTIONS:
        key = f"{a}-{b}-contract"
        nodes.append({"id": key, "name": f"{a} → {b} 调用契约", "full_name": key, "type": "data",
                      "tags": [], "pipelines": ["__default__"], "modular_pipelines": [], "layer": "contract"})
        edges.extend([{"source": a, "target": key}, {"source": key, "target": b}])
    return {"nodes": nodes, "edges": edges, "tags": [], "layers": ["contract"],
            "pipelines": [{"id": "__default__", "name": "声明的模块依赖（不是执行记录）"}],
            "modular_pipelines": {"__root__": {"id": "__root__", "name": "__root__", "inputs": [], "outputs": [],
                "children": [{"id": n["id"], "type": n["type"]} for n in nodes]}}, "selected_pipeline": "__default__"}


def mount_diagnostics(app, runner, observer):
    @app.get("/api/rebuild/diagnostics/architecture", response_model=ArchitectureResponse)
    def get_architecture():
        return architecture()

    @app.get("/api/rebuild/diagnostics/kedro", response_model=dict[str, Any])
    def get_kedro():
        return kedro_data()

    def observed(run_id):
        try:
            run, _ = runner.snapshot(run_id)
        except KeyError as exc:
            raise HTTPException(404, "run_not_found") from exc
        result = observer.read(run_id) if observer else {"run_id": run_id, "spans": [], "export_enabled": False}
        # An abrupt process exit can leave spans open; do not invent their completion times.
        if run.state in {"interrupted", "failed", "completed", "cancelled"}:
            for span in result["spans"]:
                if span["status"] == "running":
                    span["status"] = "incomplete"
        result["run_state"] = run.state
        result["semantic_mode"] = "查看根调用输入及实际 S 输出；Mock/真实模型由运行配置决定"
        return result

    @app.get("/api/rebuild/runs/{run_id}/observations", response_model=ObservationsResponse)
    def get_observations(run_id: str):
        return observed(run_id)

    @app.get("/api/rebuild/runs/{run_id}/artifacts/{artifact_id}", response_model=Any,
             description="Opaque captured JSON, not a domain or answer contract. No schema upgrading.")
    def get_artifact(run_id: str, artifact_id: str):
        trace = observed(run_id)
        refs = {s.get(field) for s in trace["spans"] for field in ("input_ref", "output_ref")}
        if not observer or not re.fullmatch(r"[a-f0-9]{64}", artifact_id) or artifact_id not in refs:
            raise HTTPException(404, "artifact_not_in_run")
        path = observer.directory / "artifacts" / f"{artifact_id}.json"
        if not path.exists():
            raise HTTPException(404, "artifact_not_recorded")
        return json.loads(path.read_text(encoding="utf-8"))
