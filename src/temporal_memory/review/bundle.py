"""Build a standalone HTML and a two-file ZIP from the pinned dev AI report."""

from __future__ import annotations

import base64
from hashlib import sha256
from importlib.resources import files
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from temporal_memory.review.data import ReviewRepository


GUIDE = """TemporalMemory 离线审批包

1. 解压整个压缩包，双击 {name}.html。使用启用 JavaScript 的浏览器即可，无需安装软件、启动服务或联网。
2. 内含 81 项 AI 初审及原文证据：38 查询、29 候选动作、14 状态片段；均是开发集代表场景。
3. 审的是题目/参考/标注/评价规则：确认成立选“通过”，无法判断选“暂缓”，确认有问题选“需修订”。通过不是说 Ours 答对。
4. 每题只考虑页面列出的可见原文和获知截止。请填写姓名/代号、结论、理由，再标记已审阅；可以修改 AI 建议。
5. 点击“导出我的审批”，把生成的 JSON 发回项目负责人。未审完也可导出，再用“导入审批草稿”继续。
6. 浏览器本地自动保存取决于设置和文件地址，不随 HTML 一起发送。务必导出 JSON；不要只把 HTML 原文件发回。
7. 导出与项目现有审批网页兼容，报告和源包哈希须匹配。审批意见不会自动改写源数据、算法或正式实验批准。

本包只有独立 HTML 与此说明。不含 .env、密钥、虚拟环境、模型、数据库或完整调用日志；“展开随包结果”查看已保存摘要。
AI 初审不是独立人工或盲审；可按自己的依据给出不同结论。
报告版本：{report_id}
报告 SHA256：{report_sha256}
数据源 SHA256：{archive_sha256}
"""


def build_bundle(root: Path, output_dir: Path | None = None, name: str = "TemporalMemory-Review-v1"):
    root = Path(root).resolve()
    output = Path(output_dir).resolve() if output_dir else root
    if not name or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in name):
        raise ValueError("bundle name must contain only letters, numbers, underscores or hyphens")
    targets = [output / f"{name}.html", output / f"{name}.zip"]
    if any(p.exists() for p in targets):
        raise FileExistsError("bundle output already exists; choose a new --name or output directory")
    repository = ReviewRepository(root)
    payload = repository.approval()
    if not payload["source_matches"]:
        raise ValueError("AI report source files changed; review the source before distributing")
    report_bytes = (root / "experiments/reports/phase5_ai_review_v1.json").read_bytes()
    if sha256(report_bytes).hexdigest() != payload["report_sha256"]:
        raise ValueError("report changed during packaging")
    embedded = {key: value for key, value in payload.items() if key != "report"}
    embedded.update(report_base64=base64.b64encode(report_bytes).decode("ascii"),
                    archive_sha256=repository.dataset.sha256, bundle_version=1)
    assets = files("temporal_memory.review").joinpath("assets")
    approval_js = assets.joinpath("approval.js").read_text(encoding="utf-8")
    offline_js = assets.joinpath("offline.js").read_text(encoding="utf-8")
    css = assets.joinpath("review.css").read_text(encoding="utf-8")
    css += "\n.offline-guide{padding:16px 20px;margin-bottom:18px;font-size:12px;line-height:1.9}.offline-guide summary{cursor:pointer;font-weight:600;color:#47658a}.offline-guide ol{padding-left:22px;margin:10px 0}.offline-guide p{color:#728197}\n"
    if any("</script" in script.lower() for script in (approval_js, offline_js)) or "</style" in css.lower():
        raise ValueError("embedded asset contains a closing HTML tag")
    hashes = ["'sha256-" + base64.b64encode(sha256(s.encode("utf-8")).digest()).decode("ascii") + "'"
              for s in (approval_js, offline_js)]
    csp = "default-src 'none'; connect-src 'none'; script-src " + " ".join(hashes) + "; style-src 'unsafe-inline'; img-src data:; object-src 'none'; base-uri 'none'; form-action 'none'"
    replacements = {"@@CSP@@": csp, "@@STYLE@@": css,
                    "@@DATA@@": json.dumps(embedded, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c"),
                    "@@APPROVAL_JS@@": approval_js, "@@OFFLINE_JS@@": offline_js}
    html = assets.joinpath("offline.html").read_text(encoding="utf-8")
    for marker, value in replacements.items():
        if html.count(marker) != 1:
            raise ValueError("invalid offline HTML template")
        html = html.replace(marker, value)
    html_bytes = html.encode("utf-8")
    guide_bytes = GUIDE.format(name=name, report_id=payload["report"]["report_id"],
                               report_sha256=payload["report_sha256"], archive_sha256=repository.dataset.sha256).encode("utf-8-sig")
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for filename, content in ((targets[0].name, html_bytes), ("使用说明.txt", guide_bytes)):
            member = ZipInfo(filename, date_time=(2026, 10, 18, 0, 0, 0))
            member.compress_type = ZIP_DEFLATED
            archive.writestr(member, content)
    zip_bytes = buffer.getvalue()
    output.mkdir(parents=True, exist_ok=True)
    for target, content in zip(targets, (html_bytes, zip_bytes)):
        with target.open("xb") as stream:
            stream.write(content)
    return {"html": str(targets[0]), "zip": str(targets[1]), "zip_bytes": len(zip_bytes),
            "zip_sha256": sha256(zip_bytes).hexdigest(), "report_sha256": payload["report_sha256"],
            "review_units": len(payload["report"]["items"])}
