"""Assemble Wally packages in place for the headless Luau CLI.

Runs `wally install`, rewrites Roblox instance `require(...)` calls to Luau string requires across each
package's Rojo tree, re-points cross-package shims under `Packages/_Index`, and generates `.luaurc`
aliases (`@<name>` and `@<name>.<Child>`). Re-runs automatically when `wally.toml`, `wally.lock`, or this
script changes.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from typing import Any

ROOT = Path(__file__).resolve().parent
PACKAGES = ROOT / "Packages"
INDEX = PACKAGES / "_Index"
LUAURC = ROOT / ".luaurc"
STAMP = PACKAGES / ".headless"  # wally install wipes Packages/

# Known upstream repositories for Wally packages whose published wally.toml omits `repository`.
REPO_FALLBACKS: dict[str, str] = {
    "elttob/fusion": "https://github.com/dphfox/Fusion",
}

ALIAS_DECL_RE = re.compile(
    r"^([ \t]*)(local|const)[ \t]+([A-Za-z_]\w*)(?:[ \t]*:[ \t]*[A-Za-z_][\w.<>, \t?|]*)?[ \t]*=[ \t]*(.+?)[ \t]*;?$",
    re.M,
)
REQUIRE_WORD_RE = re.compile(r"(?<![.\w:])require[ \t]*\(")
CAST_TAIL_RE = re.compile(r"\s*::\s*[A-Za-z_][\w.]*(?:<[^()]*>)?\s*$")
ROOT_IDENT_RE = re.compile(r"^\s*([A-Za-z_]\w*)(.*)$", re.S)
SEG_RE = re.compile(
    r"""^\s*(?:\.\s*([A-Za-z_]\w*)"""
    r"""|\[\s*(?:"([^"\\\n]+)"|'([^'\\\n]+)')\s*\]"""
    r"""|:\s*(?:WaitForChild|FindFirstChild)\s*\(\s*(?:"([^"\\\n]+)"|'([^'\\\n]+)')(?:\s*,[^)]*)?\))(.*)$""",
    re.S,
)
_LUAU_TOKEN_RE = re.compile(
    r"--\[(?P<ceq>=*)\[[\s\S]*?(?:\](?P=ceq)\]|$)"
    r"|--[^\n]*"
    r"|\[(?P<seq>=*)\[[\s\S]*?(?:\](?P=seq)\]|$)"
    r"|`(?:\\[\s\S]?|[^`\\])*`?"
    r'|"(?:\\[\s\S]?|[^"\\\n])*"?'
    r"|'(?:\\[\s\S]?|[^'\\\n])*'?"
)
_NON_NL_RE = re.compile(r"[^\n]")
ALIAS_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")
# Pristine Wally shim: require(<instance path>["scope_name@version"]["name"])
SHIM_RE = re.compile(r'\["([a-z0-9-]+)_([a-z0-9-]+)@([^"]+)"\]\["([^"]+)"\]')

PARENT_CONTAINER = ("^",)


def write_json(path: Path | str, data: Any) -> None:
    """Write UTF-8 JSON with a trailing newline."""
    Path(path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _rel(path: str | os.PathLike[str], start: str | os.PathLike[str]) -> str:
    """Format a relative Luau require path with a leading `./` or `../`."""
    rel = os.path.relpath(path, start).replace(os.sep, "/")
    return rel if rel.startswith(".") else "./" + rel


def _strip_module_ext(path: str) -> str:
    for ext in (".luau", ".lua"):
        if path.endswith(ext):
            stem = path[: -len(ext)]
            return os.path.dirname(stem) if os.path.basename(stem) == "init" else stem
    return path


def _scan_luau(src: str, *, mask_strings: bool = True) -> str:
    """Blank Luau comments (and optionally string interiors) while keeping byte offsets and newlines."""

    def replace(match: re.Match[str]) -> str:
        text = match.group(0)
        if text.startswith("--"):
            return _NON_NL_RE.sub(" ", text)
        if not mask_strings:
            return text
        if len(text) == 1:
            return '"'
        return '"' + _NON_NL_RE.sub(" ", text[1:-1]) + '"'

    return _LUAU_TOKEN_RE.sub(replace, src)


def _parse_chain(raw_expr: str, aliases: dict[str, list[str]]) -> list[str] | None:
    """Parse an instance chain rooted at `script` or a known local alias into path tokens."""
    expr = _scan_luau(raw_expr, mask_strings=False).strip()
    while True:
        expr = CAST_TAIL_RE.sub("", expr).strip()
        if not (expr.startswith("(") and expr.endswith(")")):
            break
        inner = expr[1:-1].strip()
        depth = 0
        for ch in _scan_luau(inner):
            depth += (ch == "(") - (ch == ")")
            if depth < 0:
                break
        if depth != 0:
            break
        expr = inner

    m = ROOT_IDENT_RE.match(expr)
    if not m:
        return None
    root_ident, rest = m.group(1), m.group(2)
    if root_ident == "script":
        tokens: list[str] = []
    elif root_ident in aliases:
        tokens = list(aliases[root_ident])
    else:
        return None

    while rest.strip():
        sm = SEG_RE.match(rest)
        if not sm:
            return None
        tokens.append(next(g for g in sm.groups()[:-1] if g is not None))
        rest = sm.group(6)
    return tokens


def _resolve(
    inst_dir: list[str] | tuple[str, ...],
    is_init: bool,
    tokens: list[str],
    allow_container: bool = False,
) -> list[str]:
    """Resolve `tokens` (`Parent` / child names) from a module in `inst_dir`."""
    cur = list(inst_dir)
    at_file = not is_init
    for tok in tokens:
        if tok != "Parent":
            cur.append(tok)
        elif at_file:
            pass
        elif cur == list(PARENT_CONTAINER):
            raise ValueError("navigated above package container")
        elif cur:
            cur.pop()
        elif allow_container:
            cur = list(PARENT_CONTAINER)
        else:
            raise ValueError("navigated above tree root")
        at_file = False
    return cur


def _fs_path(mounts: dict[tuple[str, ...], str], inst: list[str]) -> str:
    """Resolve instance path `inst` to its filesystem path under the deepest matching Rojo mount."""
    if inst == list(PARENT_CONTAINER):
        raise ValueError("package container is not a module")
    matching = [n for n in range(len(inst) + 1) if tuple(inst[:n]) in mounts]
    if not matching:
        raise ValueError(f"unmounted instance path: {'.'.join(inst)}")
    n = max(matching)
    base = mounts[tuple(inst[:n])]
    if n < len(inst) and os.path.isfile(base):
        raise ValueError(f"cannot traverse child under file mount: {'.'.join(inst)}")
    target = os.path.join(base, *inst[n:]) if n < len(inst) else base
    if tuple(inst[:1]) == PARENT_CONTAINER:
        stem = _strip_module_ext(target)
        candidates = (
            target,
            stem + ".luau",
            stem + ".lua",
            os.path.join(stem, "init.luau"),
            os.path.join(stem, "init.lua"),
        )
        if not any(os.path.isfile(candidate) for candidate in candidates):
            raise ValueError(f"missing sibling shim: {os.path.basename(target)}")
    return target


def _require_path(file_dir: str, target: str, is_init: bool) -> str:
    """Build the Luau string-require path from `file_dir` to `target`."""
    target = _strip_module_ext(target)
    rel = os.path.relpath(target, file_dir).replace(os.sep, "/")
    if is_init:
        if rel == ".":
            return "@self"
        if rel == ".." or rel.startswith("../"):
            return _require_path(os.path.dirname(file_dir), target, False)
        return f"@self/{rel}"
    if rel.split("/")[-1] in (".", ".."):
        return f"{_rel(os.path.dirname(target), file_dir)}/{os.path.basename(target)}"
    return _rel(target, file_dir)


def _find_requires(masked: str) -> list[tuple[int, int, int, int]]:
    """Return `(call_start, call_end, arg_start, arg_end)` spans for every `require(...)` call."""
    spans: list[tuple[int, int, int, int]] = []
    pos = 0
    n = len(masked)
    while pos < n:
        m = REQUIRE_WORD_RE.search(masked, pos)
        if not m:
            break
        open_paren = m.end() - 1
        depth = 1
        j = open_paren + 1
        while j < n and depth > 0:
            if masked[j] == "(":
                depth += 1
            elif masked[j] == ")":
                depth -= 1
            j += 1
        if depth == 0:
            spans.append((m.start(), j, open_paren + 1, j - 1))
        pos = m.end()
    return spans


def _alias_replacement(src: str, m: re.Match[str], raw_rhs: str) -> tuple[int, int, str]:
    """Build a `(start, end, replacement)` span that comments out a headless Roblox instance alias."""
    indent, kw, name = m.group(1), m.group(2), m.group(3)
    one_line_rhs = " ".join(raw_rhs.split())
    block_start: int | None = None
    for tm in _LUAU_TOKEN_RE.finditer(src, m.end(4)):
        if tm.start() >= m.end():
            break
        if tm.end() > m.end():
            block_start = tm.start()
            break
    if block_start is not None:
        eq = ""
        while f"]{eq}]" in one_line_rhs:
            eq += "="
        rep = f"{indent}{kw} {name} = nil --[{eq}[ [headless] was: {one_line_rhs} ]{eq}] "
        return (m.start(), block_start, rep)
    return (m.start(), m.end(), f"{indent}{kw} {name} = nil -- [headless] was: {one_line_rhs}")


def _active_aliases_at(
    alias_history: dict[str, list[tuple[int, list[str] | None]]],
    pos: int,
) -> dict[str, list[str]]:
    """Return the instance-alias bindings active immediately before `pos`."""
    active: dict[str, list[str]] = {}
    for name, entries in alias_history.items():
        for entry_pos, alias_toks in entries:
            if entry_pos > pos:
                break
            if alias_toks is None:
                active.pop(name, None)
            else:
                active[name] = alias_toks
    return active


def _convert_text(
    src: str,
    file_dir: str,
    inst_dir: list[str] | tuple[str, ...],
    mounts: dict[tuple[str, ...], str],
    is_init: bool,
    *,
    resolve_is_init: bool | None = None,
) -> tuple[str, int]:
    """Rewrite instance `require(...)` calls in `src`; return `(new_src, rewrite_count)`."""
    masked = _scan_luau(src)
    allow_container = PARENT_CONTAINER in mounts
    resolve_init = is_init if resolve_is_init is None else resolve_is_init
    aliases: dict[str, list[str]] = {}
    alias_history: dict[str, list[tuple[int, list[str] | None]]] = {}
    replacements: list[tuple[int, int, str]] = []

    for m in ALIAS_DECL_RE.finditer(masked):
        name = m.group(3)
        raw_rhs = src[m.start(4) : m.end(4)].rstrip("; \t")
        toks = _parse_chain(raw_rhs, aliases)
        if toks is not None:
            aliases[name] = toks
            alias_history.setdefault(name, []).append((m.end(), toks))
            replacements.append(_alias_replacement(src, m, raw_rhs))
        elif name in aliases:
            del aliases[name]
            alias_history.setdefault(name, []).append((m.end(), None))

    count = 0
    alias_ranges = [(s, e) for s, e, _ in replacements]
    for call_start, call_end, arg_start, arg_end in _find_requires(masked):
        if any(s <= call_start < e for s, e in alias_ranges):
            continue
        raw_arg = src[arg_start:arg_end]
        toks = _parse_chain(raw_arg, _active_aliases_at(alias_history, call_start))
        if toks is None:
            continue
        try:
            resolved = _resolve(inst_dir, resolve_init, toks, allow_container=allow_container)
            target = _fs_path(mounts, resolved)
            req = _require_path(file_dir, target, is_init)
        except ValueError:
            continue
        count += 1
        replacements.append((call_start, call_end, f'require("{req}")'))

    if not replacements:
        return src, 0

    replacements.sort(key=lambda item: item[0])
    pieces: list[str] = []
    cursor = 0
    for start, end, rep in replacements:
        if start < cursor:
            continue
        pieces.append(src[cursor:start])
        pieces.append(rep)
        cursor = end
    pieces.append(src[cursor:])
    return "".join(pieces), count


def _convert_file(
    path: str,
    inst_dir: list[str] | tuple[str, ...],
    mounts: dict[tuple[str, ...], str],
    *,
    resolve_is_init: bool | None = None,
) -> int:
    """Rewrite one module's instance requires in place and return the rewrite count."""
    is_init = os.path.basename(path) in ("init.luau", "init.lua")
    file_dir = os.path.dirname(path)
    src = Path(path).read_text(encoding="utf-8")
    updated, count = _convert_text(src, file_dir, inst_dir, mounts, is_init, resolve_is_init=resolve_is_init)
    if updated != src:
        Path(path).write_text(updated, encoding="utf-8")
    return count


def _convert_tree(mounts: dict[tuple[str, ...], str]) -> int:
    """Rewrite every instance require across a package's Rojo mounts."""
    count = 0
    mount_paths = {os.path.normpath(p) for k, p in mounts.items() if k != PARENT_CONTAINER}
    for inst, base in mounts.items():
        if inst == PARENT_CONTAINER:
            continue
        if os.path.isfile(base):
            if base.endswith((".luau", ".lua")):
                inst_dir = list(inst[:-1]) if inst else []
                count += _convert_file(base, inst_dir, mounts, resolve_is_init=(len(inst) == 0))
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                d for d in dirnames if os.path.normpath(os.path.join(dirpath, d)) not in mount_paths
            ]
            rel = os.path.relpath(dirpath, base)
            inst_dir = list(inst) + ([] if rel == "." else rel.split(os.sep))
            for fn in sorted(filenames):
                if fn.endswith((".luau", ".lua")):
                    path = os.path.join(dirpath, fn)
                    if os.path.normpath(path) not in mount_paths:
                        count += _convert_file(path, inst_dir, mounts)
    return count


def _mounts(pkg_root: str) -> dict[tuple[str, ...], str]:
    """Extract `{instance_path: fs_path}` from `default.project.json`, with `()` at the package root."""
    proj = os.path.join(pkg_root, "default.project.json")
    mounts: dict[tuple[str, ...], str] = {}
    if os.path.isfile(proj):
        tree = json.loads(Path(proj).read_text(encoding="utf-8")).get("tree", {})

        def walk(node: dict[str, Any], inst: tuple[str, ...]) -> None:
            if "$path" in node:
                mounts[inst] = os.path.normpath(os.path.join(pkg_root, node["$path"]))
            for k, child in node.items():
                if not k.startswith("$") and isinstance(child, dict):
                    walk(child, inst + (k,))

        walk(tree, ())
    mounts.setdefault((), os.path.normpath(pkg_root))
    container = os.path.dirname(os.path.normpath(pkg_root))
    if os.path.normpath(container) != os.path.normpath(str(INDEX)):
        mounts[PARENT_CONTAINER] = container
    return mounts


def _shim(path: str | Path) -> tuple[str, str, str, str] | None:
    """Return `(scope, name, version, package_root)` for a pristine Wally shim, else `None`."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
    m = SHIM_RE.search(text)
    if not m:
        return None
    scope, name, version, inner = m.groups()
    return scope, name, version, str(INDEX / f"{scope}_{name}@{version}" / inner)


def _valid_http_url(url: object) -> str | None:
    if isinstance(url, str) and url.startswith(("https://", "http://")) and not any(c.isspace() for c in url):
        return url
    return None


def package_meta(name: str) -> tuple[str, str, str] | None:
    """Return `(scope/name, version, repo_url)` for Wally dependency `name`, else `None`."""
    shim = _shim(PACKAGES / f"{name}.lua")
    if not shim:
        return None
    scope, pkg, version, pkg_root = shim
    ident = f"{scope}/{pkg}"
    repo: str | None = None
    wally_toml = Path(pkg_root) / "wally.toml"
    try:
        manifest = tomllib.loads(wally_toml.read_text(encoding="utf-8"))
        repo = _valid_http_url(manifest.get("package", {}).get("repository"))
    except (OSError, tomllib.TOMLDecodeError):
        repo = None
    if not repo:
        repo = REPO_FALLBACKS.get(ident, f"https://github.com/{ident}")
    return ident, version, repo


def _stamp() -> str:
    h = hashlib.sha256()
    for path in (ROOT / "wally.toml", ROOT / "wally.lock", Path(__file__).resolve()):
        if path.is_file():
            data = path.read_bytes()
            h.update(f"{path.name}:{len(data)}\n".encode("utf-8"))
            h.update(data)
    return h.hexdigest()


def _valid_alias_key(key: str) -> bool:
    return key != "self" and bool(ALIAS_KEY_RE.match(key))


def assemble() -> None:
    """Install Wally packages and rewrite their module trees for headless Luau."""
    print("# wally install", flush=True)
    subprocess.run(["wally", "install"], cwd=ROOT, check=True, timeout=120)
    aliases: dict[str, str] = {}
    converted: set[str] = set()
    for shim in sorted(glob.glob(str(PACKAGES / "*.lua"))):
        target = _shim(shim)
        if not target:
            continue
        name = os.path.splitext(os.path.basename(shim))[0]
        mounts = _mounts(target[3])
        print(f"  @{name}: {_convert_tree(mounts)} instance-require(s) rewritten")
        converted.add(mounts[()])
        for inst, src in mounts.items():
            if inst == PARENT_CONTAINER:
                continue
            key = ".".join((name, *inst))
            if _valid_alias_key(key):
                aliases[key] = _rel(_strip_module_ext(src), ROOT)
    if not aliases:
        sys.exit("error: wally install wrote no Packages/*.lua shims (empty [dependencies]?)")
    for shim in sorted(glob.glob(str(INDEX / "*" / "*.lua"))):
        target = _shim(shim)
        if target:
            mounts = _mounts(target[3])
            if mounts[()] not in converted:
                _convert_tree(mounts)
                converted.add(mounts[()])
            req = _rel(_strip_module_ext(mounts[()]), os.path.dirname(shim))
            Path(shim).write_text(f'return require("{req}")\n', encoding="utf-8")
    write_json(LUAURC, {"aliases": dict(sorted(aliases.items()))})
    STAMP.write_text(_stamp() + "\n", encoding="utf-8")


def ensure() -> None:
    """Run `assemble()` when `Packages/` or `.luaurc` is missing or out of date."""
    try:
        deps = tomllib.loads((ROOT / "wally.toml").read_text(encoding="utf-8")).get("dependencies", {})
        dep_names = sorted(deps.keys()) if isinstance(deps, dict) else []
        expected_shims = all((PACKAGES / f"{dep}.lua").is_file() for dep in dep_names)
        current = (
            STAMP.read_text(encoding="utf-8").strip() == _stamp()
            and LUAURC.is_file()
            and INDEX.is_dir()
            and expected_shims
        )
    except (OSError, tomllib.TOMLDecodeError):
        current = False
    if not current:
        print("packages not assembled (or out of date), assembling", file=sys.stderr)
        assemble()


if __name__ == "__main__":
    assemble()
