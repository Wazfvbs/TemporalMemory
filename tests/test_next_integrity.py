"""Exercise the offline integrity guard in temporary Git work trees."""

from pathlib import Path
import subprocess

import pytest

from scripts.check_next_integrity import ARCHIVE, audit


def put(root, path, content):
    dest = root / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)


@pytest.fixture
def workspace(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    put(tmp_path, ".gitignore", "runs/\n")
    put(tmp_path, "PLAN.md", """# Plan
source: architecture | docs/plan/ARCHITECTURE.md
source: tasks | docs/plan/NEXT_TASKS.md
source: evidence | docs/plan/NEXT_EVIDENCE.md
""")
    put(tmp_path, "docs/plan/ARCHITECTURE.md", """## 核心模块 {#core}
module: 核心
files: [src/temporal_memory_next/**]
""")
    put(tmp_path, "docs/plan/NEXT_TASKS.md", """component: core
- [x] 检查 {#next-check}
  blocked-by: 可读说明
""")
    put(tmp_path, "docs/plan/NEXT_EVIDENCE.md", "## 结果 {#evidence}\napplies-to: [core, next-check]\n")
    put(tmp_path, "src/temporal_memory_next/example.py", "# import temporal_memory\nimport temporal_memory_next\n")
    put(tmp_path, "docs/中 文.md", """# 记忆 **历史**
# 记忆 **历史**
<a id="view"></a>
""")
    put(tmp_path, "README.md", """[重复标题][dup] · [中文标题](docs/%E4%B8%AD%20%E6%96%87.md#记忆-历史)
[显式 HTML 锚点](<docs/中 文.md#view>) · [任务](docs/plan/NEXT_TASKS.md#next-check)

[dup]: <docs/中 文.md#记忆-历史-1>

`[示例](runs/outputs.md)` 以及本机工件 `runs/local.md`。

```md
[示例](不存在.md)
```
""")
    return tmp_path


def test_untracked_documents_headings_links_and_plan_ids(workspace):
    result = audit(workspace)
    assert result.issues == []
    assert result.counts["markdown_files"] == 6
    assert result.counts["fragment_links"] == 5
    assert result.counts["plan_modules"] == result.counts["plan_tasks"] == 1


def test_missing_local_targets_even_if_ignored_artifact_exists(workspace):
    put(workspace, "runs/local.md", "# Not shared\n")
    put(workspace, "added.md", """[不可移植](runs/local.md) · [失效标题](<docs/中 文.md#无>)
![图片](missing.png)

[另一个报告][later]

[later]: missing-report.md

`docs/plan/MISSING.md`
""")
    result = audit(workspace)
    for detail in ("runs/local.md", "#%E6%97%A0", "missing.png", "missing-report.md", "docs/plan/MISSING.md"):
        assert any(detail in line for line in result.issues), result.issues


def test_plan_ownership_and_reference_types(workspace):
    put(workspace, "docs/plan/NEXT_EVIDENCE.md", """applies-to: [unknown]
component: next-check
connects: missing | 未注册的组件
files: [src/missing/**]
- [x] 重复定义 {#next-check}
""")
    result = audit(workspace)
    for diagnostic in ("applies-to: unknown", "component: next-check", "connects: missing",
                       "missing plan file pattern", "duplicate plan ID", "ID outside declared source"):
        assert any(diagnostic in issue for issue in result.issues), result.issues


def test_import_syntax_and_text_encoding(workspace):
    put(workspace, "src/temporal_memory_next/cross.py", """from temporal_memory.contracts import Fact
import temporal_memory.memory as old
import importlib as loader
from importlib import import_module as load
load("temporal_memory")
loader.import_module(name="temporal_memory.api")
__import__("temporal_memory.storage")
""")
    put(workspace, "broken.md", "bad ???\nanother \ufffd\n\u9225?\n")
    put(workspace, "bom.md", b"\xef\xbb\xbf# correct words\n")
    put(workspace, "invalid.md", b"\xff")
    result = audit(workspace)
    assert sum("legacy import" in issue for issue in result.issues) == 5
    assert sum("damaged text" in issue for issue in result.issues) == 3
    assert sum("UTF-8 BOM" in issue for issue in result.issues) == 1
    assert sum("invalid UTF-8" in issue for issue in result.issues) == 1


def test_archive_exceptions_require_original_digest(workspace):
    original = (Path(__file__).resolve().parents[1] / ARCHIVE).read_bytes()
    put(workspace, ARCHIVE, original)
    assert audit(workspace).counts["known_frozen_lines"] == 2
    put(workspace, ARCHIVE, original + b"\n")
    changed = audit(workspace)
    assert changed.counts["known_frozen_lines"] == 0
    assert any("frozen document digest changed" in issue for issue in changed.issues)
    assert sum("damaged text" in issue for issue in changed.issues) == 2
