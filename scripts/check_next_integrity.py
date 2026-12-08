"""Check repository Markdown, structured plan references and next-package imports offline."""

import ast
from collections import Counter
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import posixpath
import re
import subprocess
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "docs/archive/design/PROJECT_V0_3_20261123.md"
# The original Git LF blob and the same checkout with core.autocrlf on Windows.
ARCHIVE_HASHES = {
    "1a2cabb2c8a5cd9a58c34f75c00c27efa625948449cb45049f7a2fb8ff8c158d",
    "bd93671288a41b1962f8b5e53c84f65e4f716af0b35ee3081f330e0bfc2a7b9e",
}
CORRUPTION = re.compile(r"\?{3,}|\ufffd|\u9225\?")
DECLARED_ID = re.compile(r"\{#([\w-]+)\}\s*$")
PLAN_METADATA = re.compile(r"^\s*(source|files|component|connects|links|needs|applies-to):\s*(.*)$")


@dataclass
class Report:
    counts: Counter = field(default_factory=Counter)
    issues: list[str] = field(default_factory=list)

    def error(self, name, line, kind, detail):
        self.issues.append(f"{name}:{line}: {kind}: {detail}")


class HtmlReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = set()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for key in ("id", "name"):
            if attrs.get(key) and (key == "id" or tag == "a"):
                self.anchors.add(attrs[key])
        for key in ("href", "src"):
            if attrs.get(key):
                self.urls.append(attrs[key])


@dataclass
class Document:
    anchors: set[str] = field(default_factory=set)
    urls: list[tuple[int, str]] = field(default_factory=list)
    metadata: list[tuple[int, str, str]] = field(default_factory=list)
    definitions: list[tuple[int, str, str]] = field(default_factory=list)
    plan_paths: list[tuple[int, str]] = field(default_factory=list)


def parse_markdown(parser, name, content):
    doc = Document()
    environment = {}
    code_lines = set()
    used_slugs = set()
    tokens = parser.parse(content, environment)
    line = 1
    for index, token in enumerate(tokens):
        if token.map:
            line = token.map[0] + 1
        if token.type in {"fence", "code_block"}:
            code_lines.update(range(line, token.map[1] + 1))
            continue
        children = token.children or []
        if token.type == "inline" and index and tokens[index - 1].type == "heading_open":
            title = "".join(t.content for t in children if t.type in {"text", "code_inline", "image"})
            slug = re.sub(r"[^\w\s-]", "", title.lower()).replace(" ", "-")
            candidate = slug
            suffix = 0
            while candidate in used_slugs:
                suffix += 1
                candidate = f"{slug}-{suffix}"
            used_slugs.add(candidate)
            doc.anchors.add(candidate)
        for part in [token, *children]:
            if part.type in {"html_block", "html_inline"}:
                html = HtmlReferences()
                html.feed(part.content)
                doc.anchors.update(html.anchors)
                doc.urls.extend((line, url) for url in html.urls)
            elif part.type in {"link_open", "image"}:
                doc.urls.append((line, part.attrs["href" if part.type == "link_open" else "src"]))
            elif part.type in {"text", "code_inline"}:
                paths = re.findall(r"(?<![\w/])docs/plan/[\w/-]+\.md\b", part.content)
                doc.plan_paths.extend((line, path) for path in paths)

    # Also validate unused reference-style destinations.
    for ref in environment.get("references", {}).values():
        doc.urls.append((ref["map"][0] + 1, ref["href"]))
    if name.startswith("docs/plan/") or name == "PLAN.md":
        for line, raw in enumerate(content.splitlines(), 1):
            if line in code_lines:
                continue
            if match := PLAN_METADATA.match(raw):
                doc.metadata.append((line, match[1], match[2]))
            if match := DECLARED_ID.search(raw):
                if raw.startswith("#"):
                    kind = "module"
                elif re.match(r"^\s*- \[[ x!~]\] ", raw):
                    kind = "task"
                else:
                    continue
                doc.definitions.append((line, kind, match[1]))
                doc.anchors.add(match[1])
    return doc


def check_links(root, names, documents, report):
    targets = names | {p.as_posix() for name in names for p in Path(name).parents}
    for name, doc in documents.items():
        for line, url in doc.urls:
            target = urlsplit(url)
            if target.netloc or target.scheme in {"http", "https", "mailto", "tel", "ftp"}:
                continue
            path = unquote(target.path)
            dest = posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) if path else name
            report.counts["local_links"] += 1
            if target.scheme or dest not in targets or not (root / dest).exists():
                report.error(name, line, "missing repository target", url)
                continue
            if anchor := unquote(target.fragment):
                report.counts["fragment_links"] += 1
                if dest in documents:
                    valid = anchor in documents[dest].anchors
                elif Path(dest).suffix.lower() in {".html", ".htm"}:
                    html = HtmlReferences()
                    html.feed((root / dest).read_text(encoding="utf-8"))
                    valid = anchor in html.anchors
                else:
                    lines = re.fullmatch(r"L(\d+)(?:-L(\d+))?", anchor)
                    valid = bool(lines and (root / dest).is_file()
                                 and 1 <= int(lines[1]) <= int(lines[2] or lines[1])
                                 <= len((root / dest).read_bytes().splitlines()))
                if not valid:
                    report.error(name, line, "missing anchor", url)


def check_plan(names, documents, report):
    definitions = {}
    sources = {}
    for line, key, value in documents.get("PLAN.md", Document()).metadata:
        if key != "source":
            continue
        role, _, path = value.partition("|")
        role, path = role.strip(), path.strip()
        report.counts["plan_sources"] += 1
        if path not in documents or role not in {"architecture", "tasks", "design", "evidence"}:
            report.error("PLAN.md", line, "invalid plan source", value)
        elif path in sources:
            report.error("PLAN.md", line, "duplicate plan source", path)
        sources[path] = role
    if not sources:
        report.error("PLAN.md", 1, "missing plan source", "no structured sources declared")
    for name, doc in documents.items():
        for line, kind, ident in doc.definitions:
            if kind == "module" and sources.get(name) != "architecture":
                # Explicit section anchors in design/evidence are not module IDs.
                continue
            report.counts[f"plan_{kind}s"] += 1
            if ident in definitions:
                report.error(name, line, "duplicate plan ID", ident)
            if sources.get(name) != {"module": "architecture", "task": "tasks"}[kind]:
                report.error(name, line, "ID outside declared source", ident)
            definitions[ident] = kind
    for name, doc in documents.items():
        for line, path in doc.plan_paths:
            report.counts["plan_path_mentions"] += 1
            if path not in documents:
                report.error(name, line, "missing plan document", path)
        for line, key, value in doc.metadata:
            if key == "source":
                continue
            for item in value.split("|", 1)[0].strip().strip("[]").split(","):
                item = item.strip()
                report.counts["plan_references"] += 1
                if key == "files":
                    # Use the Git inventory, so an ignored or untracked build product
                    # cannot satisfy an ownership pattern in a fresh checkout.
                    if item.endswith("/**"):
                        exists = any(path.startswith(item[:-2]) for path in names)
                    else:
                        exists = any(path.count("/") == item.count("/") and fnmatchcase(path, item)
                                     for path in names)
                    if not exists:
                        report.error(name, line, "missing plan file pattern", item)
                elif item not in definitions or (key != "applies-to" and definitions[item] != "module"):
                    report.error(name, line, "dangling plan ID", f"{key}: {item}")


def check_imports(name, source, report):
    tree = ast.parse(source, filename=name)
    import_functions = {"__import__"}
    module_aliases = set()
    for node in ast.walk(tree):
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
            module_aliases.update(a.asname or a.name for a in node.names if a.name == "importlib")
        elif isinstance(node, ast.ImportFrom) and not node.level:
            modules = [node.module or ""]
            if node.module == "importlib":
                import_functions.update(a.asname or a.name for a in node.names if a.name == "import_module")
        for module in modules:
            if module.split(".")[0] == "temporal_memory":
                report.error(name, node.lineno, "legacy import", module)
    import_functions.update(f"{alias}.import_module" for alias in module_aliases)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or ast.unparse(node.func) not in import_functions:
            continue
        target = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "name"), None)
        if isinstance(target, ast.Constant) and isinstance(target.value, str):
            if target.value.split(".")[0] == "temporal_memory":
                report.error(name, node.lineno, "legacy import", target.value)


def audit(root):
    # NUL framing preserves spaces, non-ASCII names and literal newlines.
    listing = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root)
    names = {name for name in listing.decode("utf-8").split("\0") if name and (root / name).is_file()}
    report = Report()
    documents = {}
    parser = MarkdownIt("commonmark").enable("table")
    for name in sorted(names):
        markdown = name.lower().endswith(".md")
        next_module = name.startswith("src/temporal_memory_next/") and name.endswith(".py")
        if not (markdown or next_module):
            continue
        key = "markdown_files" if markdown else "next_python_files"
        report.counts[key] += 1
        data = (root / name).read_bytes()
        if data.startswith(b"\xef\xbb\xbf"):
            report.error(name, 1, "UTF-8 BOM", "write UTF-8 without BOM")
        try:
            source = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            report.error(name, data[:error.start].count(b"\n") + 1, "invalid UTF-8", str(error))
            continue
        if next_module:
            try:
                check_imports(name, source, report)
            except SyntaxError as error:
                report.error(name, error.lineno, "invalid Python", error.msg)
            continue
        frozen = name == ARCHIVE and hashlib.sha256(data).hexdigest() in ARCHIVE_HASHES
        if name == ARCHIVE and not frozen:
            report.error(name, 1, "frozen document digest changed", "expected original LF or CRLF snapshot")
        for line, raw in enumerate(source.splitlines(), 1):
            if CORRUPTION.search(raw):
                if frozen and line in {504, 508}:
                    report.counts["known_frozen_lines"] += 1
                else:
                    report.error(name, line, "damaged text", "replacement character, repeated question marks or broken dash")
        documents[name] = parse_markdown(parser, name, source)
    check_links(root, names, documents, report)
    check_plan(names, documents, report)
    return report


if __name__ == "__main__":
    result = audit(ROOT)
    for issue in result.issues:
        print(issue)
    print(" ".join(f"{key}={count}" for key, count in sorted(result.counts.items())),
          f"errors={len(result.issues)}")
    raise SystemExit(bool(result.issues))
