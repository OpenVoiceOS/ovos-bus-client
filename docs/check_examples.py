#!/usr/bin/env python3
"""Compare the documented names and defaults with the source files.

Reads the sources as text or as an AST. It imports only the standard library
and runs no code of the package.
"""
import ast
import json
import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG = ROOT / "ovos_bus_client"
errors = []


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def tree(path):
    return ast.parse(read(path))


def check(label, documented, actual):
    print(f"{label}: {len(documented)} documented, {len(actual)} in source")
    if documented != actual:
        errors.append(f"{label}\n  documented: {documented}\n  source:     {actual}")


def table(path, heading):
    """The rows of the first table whose header row is ``heading``."""
    lines = read(path).splitlines()
    start = lines.index(heading) + 2
    rows = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def plain(cell):
    return cell.split("`")[1] if "`" in cell else cell


def classes(path):
    return {n.name: n for n in tree(path).body if isinstance(n, ast.ClassDef)}


def methods(path, name):
    return {n.name for n in classes(path)[name].body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def signature(path, name):
    init = next(n for n in classes(path)[name].body
                if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    args = init.args.args[1:]
    defaults = [None] * (len(args) - len(init.args.defaults)) + init.args.defaults
    return [f"{a.arg}={ast.unparse(d)}" if d else a.arg
            for a, d in zip(args, defaults)]


def documented_signature(path, name):
    match = re.search(rf"^{name}\(([^)]*)\)", read(path), re.M)
    return [part.strip().replace('"', "'") for part in match[1].split(",")]


# console scripts
scripts = tomllib.loads(read("pyproject.toml"))["project"]["scripts"]
for page in ("README.md", "docs/scripts.md"):
    rows = table(page, "| Command | What it does |" if page == "README.md"
                 else "| Command | Message |")
    check(f"console scripts in {page}",
          sorted(plain(r[0]).split()[0] for r in rows), sorted(scripts))

# every page is in the index and in the README
pages = sorted(p.name for p in (ROOT / "docs").glob("*.md") if p.name != "index.md")
check("pages in docs/index.md",
      sorted(set(re.findall(r"\]\(([\w-]+\.md)\)", read("docs/index.md")))), pages)
check("pages in README.md",
      sorted(set(re.findall(r"\]\(docs/([\w-]+\.md)\)", read("README.md"))) - {"index.md"}),
      pages)

# client constructors and class attributes
client_py = "ovos_bus_client/client/client.py"
for page, path, name in (
        ("docs/client.md", client_py, "MessageBusClient"),
        ("docs/async_client.md", "ovos_bus_client/client/async_client.py",
         "AsyncMessageBusClient")):
    check(f"signature of {name}", documented_signature(page, name),
          signature(path, name))
attributes = {t.id: ast.literal_eval(n.value)
              for n in classes(client_py)["MessageBusClient"].body
              if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
              for t in n.targets}
rows = table("docs/client.md", "| Attribute | Value | Meaning |")
check("reconnect attributes", {plain(r[0]): float(plain(r[1])) for r in rows},
      {plain(r[0]): attributes[plain(r[0])] for r in rows})

# server address defaults
conf_functions = {n.name: n for n in tree("ovos_bus_client/conf.py").body
                  if isinstance(n, ast.FunctionDef)}


def conf_defaults(name):
    source = ast.unparse(conf_functions[name])
    found = dict(re.findall(r"config\.get\('(\w+)'\) or ('[^']*'|\d+)", source))
    found = {k: str(ast.literal_eval(v)) for k, v in found.items()}
    found["ssl"] = re.search(r"config\.get\('ssl', (\w+)\)", source)[1]
    return found


lines = read("docs/configuration.md")
server, gui = lines.split("## GUI socket")
for label, text, function in (("websocket", server, "load_message_bus_config"),
                              ("gui", gui, "load_gui_message_bus_config")):
    block = text[text.index("| Key | Default | Effect |"):].split("\n\n")[0]
    documented = dict(re.findall(r"^\| `(\w+)` \| `([^`]*)` \|", block, re.M))
    check(f"{label} section defaults", documented, conf_defaults(function))

# bus flags
flags = {}
for node in ast.walk(tree(client_py)):
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_bus_flag":
        env, key = (ast.literal_eval(a) for a in node.args[:2])
        default = next(ast.literal_eval(k.value) for k in node.keywords
                       if k.arg == "default")
        flags[key] = (env, str(default))
rows = table("docs/configuration.md",
             "| Key | Environment variable | Default | Effect |")
check("bus flags", {plain(r[0]): (plain(r[1]), plain(r[2])) for r in rows}, flags)

# media search defaults
ocp = read("ovos_bus_client/apis/ocp.py")
found = dict(re.findall(r"self\.config\.get\(\"(\w+)\", ([\w.]+)\)", ocp))
rows = table("docs/apis.md", "| Config key | Default |")
check("OCPQuery defaults", {plain(r[0]): plain(r[1]) for r in rows}, found)

# methods named in the API tables
for page, header, path, names in (
        ("docs/session.md", "| Method | Effect |", "ovos_bus_client/session.py",
         ("Session", "SessionManager")),
        ("docs/apis.md", "| Method | Effect |", "ovos_bus_client/apis/gui.py",
         ("GUIInterface",)),
        ("docs/apis.md", "| Method | Topic |", "ovos_bus_client/apis/ocp.py",
         ("OCPInterface",))):
    # SessionManager gets some of its methods by assignment, so for it read
    # every function and assigned name of the file
    defined = set()
    for name in names:
        defined |= methods(path, name) if name in classes(path) else set()
    if "SessionManager" in names:
        for pair in re.findall(r"^\s*(?:SessionManager\.(\w+) =|def (\w+)\()",
                               read(path), re.M):
            defined.update(filter(None, pair))
    listed = set()
    lines = read(page).splitlines()
    for index, line in enumerate(lines):
        if line != header:
            continue
        for row in lines[index + 2:]:
            if not row.startswith("|"):
                break
            for span in re.findall(r"`([^`]*)`", row.split("|")[1]):
                listed.add(span.split("(")[0])
    # these two come from the SessionManager of ovos-spec-tools
    inherited = ({"get_default_session", "fold_inbound"}
                 if "SessionManager" in names else set())
    check(f"methods of {', '.join(names)} in {page}",
          sorted(listed - inherited), sorted(listed & defined - inherited))

# scheduler topics and data limit
topics_py = read("ovos_bus_client/util/scheduled_events/topics.py")
topics = dict(re.findall(r'^SCHEDULER_(\w+) = "([^"]+)"', topics_py, re.M))
requests = sorted(v for k, v in topics.items() if not k.endswith("_RESPONSE"))
rows = table("docs/scheduler.md", "| Topic | Use |")
check("scheduler topics", sorted(plain(r[0]) for r in rows), requests)
limit = re.search(r"^MAX_DATA_BYTES = (\d+)",
                  read("ovos_bus_client/util/scheduled_events/records.py"), re.M)[1]
check("scheduler data limit",
      re.findall(r"at most (\d+) bytes", read("docs/scheduler.md")), [limit])

# python blocks parse, json blocks load, imported names exist
imported = 0
for page in ["README.md", *(f"docs/{p}" for p in [*pages, "index.md"])]:
    text = read(page)
    for block in re.findall(r"^```json\n(.*?)^```", text, re.M | re.S):
        try:
            json.loads(block)
        except ValueError as error:
            errors.append(f"{page}: JSON block: {error}")
    for block in re.findall(r"^```python\n(.*?)^```", text, re.M | re.S):
        try:
            # a constructor signature is not Python that parses
            if re.match(r"\w+\(\w+(=None|: \w+)", block):
                continue
            parsed = ast.parse(block)
        except SyntaxError as error:
            errors.append(f"{page}: python block: {error}")
            continue
        for node in ast.walk(parsed):
            if not isinstance(node, ast.ImportFrom) or \
                    not node.module.startswith("ovos_bus_client"):
                continue
            base = ROOT / node.module.replace(".", "/")
            source = base / "__init__.py" if base.is_dir() else base.with_suffix(".py")
            if not source.is_file():
                errors.append(f"{page}: no module {node.module}")
                continue
            names = set()
            for item in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                if isinstance(item, (ast.ClassDef, ast.FunctionDef)):
                    names.add(item.name)
                elif isinstance(item, ast.ImportFrom):
                    names.update(a.asname or a.name for a in item.names)
                elif isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
                    names.add(item.id)
            for alias in node.names:
                imported += 1
                if alias.name not in names:
                    errors.append(f"{page}: {node.module} has no {alias.name}")
print(f"imported names checked: {imported}")

for error in errors:
    print(f"DIFF {error}")
print(f"{len(errors)} difference(s)")
raise SystemExit(1 if errors else 0)
