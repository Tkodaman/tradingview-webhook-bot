"""Kod tabanı bilgi grafiği (graphify'dan uyarlandı, yalnız AST, LLM yok, ek paket yok):
python tools/code_graph.py  ->  docs/code_graph/graph.json + docs/code_graph/GRAPH_REPORT.md
Kenarlar: import (EXTRACTED), aynı modül çağrısı (EXTRACTED), modüller arası çağrı adı tek tanımla eşleşirse INFERRED,
birden çok tanımla eşleşirse AMBIGUOUS. Yalnız okur; bot kodunu ve durum dosyalarını değiştirmez."""
import ast, json, os, subprocess, sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "code_graph")


def tracked_py():
    r = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True)
    return [p for p in r.stdout.splitlines() if p.strip()]


def mod_name(rel):
    parts = rel[:-3].replace("\\", "/").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def analyze(files):
    mods, defs_by_name = {}, defaultdict(set)
    trees = {}
    for rel in files:
        name = mod_name(rel)
        try:
            with open(os.path.join(ROOT, rel), "r", encoding="utf-8", errors="replace") as f:
                tree = ast.parse(f.read(), filename=rel)
        except SyntaxError:
            continue
        trees[name] = tree
        defs = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defs.add(node.name)
                defs_by_name[node.name].add(name)
        mods[name] = {"file": rel.replace("\\", "/"), "defs": sorted(defs), "lines": 0}
    known = set(mods)

    def resolve_import(mod_from, target):
        # tam eşleşme ya da en uzun önek; repo dışıysa None
        cands = [target] + [".".join(target.split(".")[:i]) for i in range(len(target.split(".")) - 1, 0, -1)]
        for c in cands:
            if c in known:
                return c
        return None

    edges, imported_names = [], defaultdict(dict)  # imported_names[mod][local_name] = source module
    for name, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    t = resolve_import(name, a.name)
                    if t and t != name:
                        edges.append((name, t, "imports", "EXTRACTED"))
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                t = resolve_import(name, node.module)
                if t and t != name:
                    edges.append((name, t, "imports", "EXTRACTED"))
                    for a in node.names:
                        imported_names[name][a.asname or a.name] = t

    seen_calls = set()
    for name, tree in trees.items():
        local = set(mods[name]["defs"])
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if isinstance(f, ast.Name):
                callee = f.id
            elif isinstance(f, ast.Attribute):
                callee = f.attr
            else:
                continue
            if callee in local:
                tgt, conf = name, "EXTRACTED"
            elif callee in imported_names[name]:
                tgt, conf = imported_names[name][callee], "EXTRACTED"
            else:
                owners = defs_by_name.get(callee, set()) - {name}
                # x.get() gibi nesne metodları (dict/list/...) tanımla karışır; yalnız tek sahipli Name çağrıları yorumlanır
                if len(owners) == 1 and isinstance(f, ast.Name):
                    tgt, conf = next(iter(owners)), "INFERRED"
                elif len(owners) > 1 and isinstance(f, ast.Name):
                    tgt, conf = "|".join(sorted(owners)), "AMBIGUOUS"
                else:
                    continue
            key = (name, tgt, callee, conf)
            if key in seen_calls or tgt == name and conf != "EXTRACTED":
                continue
            seen_calls.add(key)
            edges.append((name, tgt, f"calls:{callee}", conf))
    return mods, edges


def report(mods, edges):
    deg = Counter()
    kinds = Counter(e[3] for e in edges)
    for s, t, _, _ in edges:
        deg[s] += 1
        deg[t.split("|")[0]] += 1
    callers = Counter(e[2].split(":", 1)[1] for e in edges if e[2].startswith("calls:"))
    lines = [
        "# Kod grafiği raporu",
        "",
        f"Modül: {len(mods)} | Kenar: {len(edges)}",
        "",
        "Kenar türleri: " + ", ".join(f"{k}={v}" for k, v in kinds.most_common()),
        "",
        "## God modüller (en çok bağlantılı, ilk 20)",
        "",
    ]
    for m, d in deg.most_common(20):
        if m in mods:
            lines.append(f"- `{m}` ({mods[m]['file']}): {d} bağlantı")
    lines += ["", "## En çok çağrılan adlar (ilk 20)", ""]
    for n, c in callers.most_common(20):
        lines.append(f"- `{n}`: {c} çağrı kenarı")
    lines += ["", "## Belirsiz kenarlar (AMBIGUOUS, ilk 15)", ""]
    amb = [e for e in edges if e[3] == "AMBIGUOUS"][:15]
    for s, t, k, _ in amb:
        lines.append(f"- `{s}` -> `{t}` ({k})")
    lines.append("")
    return "\n".join(lines)


def main():
    files = tracked_py()
    mods, edges = analyze(files)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "graph.json"), "w", encoding="utf-8") as f:
        json.dump({"nodes": [{"id": m, **v} for m, v in sorted(mods.items())],
                   "edges": [{"source": s, "target": t, "relation": k, "confidence": c} for s, t, k, c in edges]},
                  f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "GRAPH_REPORT.md"), "w", encoding="utf-8") as f:
        f.write(report(mods, edges))
    print(f"modül={len(mods)} kenar={len(edges)} -> {os.path.relpath(OUT, ROOT)}")


if __name__ == "__main__":
    sys.exit(main())
