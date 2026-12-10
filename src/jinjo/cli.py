"""Command line interface: ``jinjo convert …``."""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

DEFAULT_GLOBS = ["*.j2", "*.jinja", "*.jinja2", "*.tmpl", "*.tpl"]

NOTES = """\
Notes on semantics (not visible per file):
  * Undefined variables raise an error in jinjo instead of rendering as ''.
  * jinjo has no autoescaping: HTML is not escaped automatically.
  * Values set in includes, loops and blocks stay local, as in Jinja; use
    {% set x = … -> parent %} or -> export where Jinja needed namespace().
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jinjo")
    sub = parser.add_subparsers(dest="command", required=True)
    conv = sub.add_parser(
        "convert", help="convert Jinja templates and report what is not supported"
    )
    conv.add_argument("paths", nargs="+", type=Path, help="template files or directories")
    conv.add_argument("--out", type=Path, help="write converted templates (without errors) here")
    conv.add_argument(
        "--glob",
        action="append",
        help=f"file patterns inside directories (default: {' '.join(DEFAULT_GLOBS)})",
    )
    conv.add_argument(
        "--trim-blocks",
        action="store_true",
        help="the templates were written for trim_blocks=True and lstrip_blocks=True",
    )
    conv.add_argument(
        "--keep-trailing-newline",
        action="store_true",
        help="the templates were written for keep_trailing_newline=True",
    )
    conv.add_argument("--summary-only", action="store_true", help="print only the summary")
    args = parser.parse_args(argv)
    return _convert(args)


def _files(paths: list[Path], globs: list[str]) -> list[tuple[Path, Path]]:
    """(file, path relative to its input root)"""
    out = []
    for p in paths:
        if p.is_dir():
            found = {f for g in globs for f in p.rglob(g) if f.is_file()}
            out += [(f, f.relative_to(p)) for f in sorted(found)]
        elif p.is_file():
            out.append((p, Path(p.name)))
        else:
            print(f"jinjo: {p}: not found", file=sys.stderr)
    return out


def _convert(args) -> int:
    try:
        import jinja2
    except ImportError:
        print("jinjo convert needs Jinja2: pip install 'jinjo[convert]'", file=sys.stderr)
        return 2
    from .convert import ERROR, convert

    jinja_env = jinja2.Environment(
        trim_blocks=args.trim_blocks,
        lstrip_blocks=args.trim_blocks,
        keep_trailing_newline=args.keep_trailing_newline,
    )
    files = _files(args.paths, args.glob or DEFAULT_GLOBS)
    kinds: Counter[tuple[str, str]] = Counter()
    files_per_kind: defaultdict[tuple[str, str], set[Path]] = defaultdict(set)
    ok = written = 0
    for path, rel in files:
        try:
            source = path.read_text("utf-8")
        except UnicodeDecodeError:
            print(f"{path}: skipped (not UTF-8)", file=sys.stderr)
            continue
        result = convert(source, str(path), jinja_env=jinja_env)
        ok += result.ok
        for issue in result.issues:
            kinds[(issue.severity, issue.kind)] += 1
            files_per_kind[(issue.severity, issue.kind)].add(path)
        if result.issues and not args.summary_only:
            print(path)
            for i in result.issues:
                print(f"  {i.line:>5}  {i.severity:<7}  {i.message}")
        if args.out and result.ok:
            target = args.out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(result.text, "utf-8")
            written += 1

    print()
    print(f"{len(files)} templates, {ok} convertible without errors", end="")
    print(f", {written} written to {args.out}" if args.out else "")
    if kinds:
        print()
        print(f"  {'severity':<8}  {'kind':<24}  {'count':>5}  {'files':>5}")
        for (severity, kind), count in sorted(
            kinds.items(), key=lambda kv: (kv[0][0] != ERROR, -len(files_per_kind[kv[0]]))
        ):
            n_files = len(files_per_kind[(severity, kind)])
            print(f"  {severity:<8}  {kind:<24}  {count:>5}  {n_files:>5}")
    print()
    print(NOTES)
    return 0 if ok == len(files) else 1


if __name__ == "__main__":
    sys.exit(main())
