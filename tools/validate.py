#!/usr/bin/env python3
"""Check index.json: the schema (schema/index.schema.json), the rules a schema cannot say (unique
names, sorted entries, a pinned entry's files, safe paths) and the committed format.

  python3 tools/validate.py [--fix] [INDEX]

--fix sorts the entries and rewrites the file in the committed format; it changes no value.
Exit 0 when the index is valid, 1 with each problem otherwise.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import skillmeta  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('index', nargs='?', type=Path, default=skillmeta.INDEX)
    parser.add_argument('--fix', action='store_true', help='sort the entries and rewrite the committed format')
    args = parser.parse_args(argv)
    try:
        text = args.index.read_text(encoding='utf-8')
        index = skillmeta.load_index(args.index)
    except (OSError, ValueError) as exc:
        print(f'validate: cannot read {args.index}: {exc}')
        return 1
    if args.fix and isinstance(index, dict) and isinstance(index.get('skills'), list):
        index['skills'].sort(key=lambda e: str(e.get('name')) if isinstance(e, dict) else '')
    problems = skillmeta.index_problems(index)
    if not problems:
        canonical = skillmeta.dump_index(index)
        if args.fix and canonical != text:
            args.index.write_text(canonical, encoding='utf-8')
            text = canonical
        if canonical != text:
            problems.append('not in the committed format: python3 tools/validate.py --fix rewrites it')
    for problem in problems:
        print(f'validate: {problem}')
    if not problems:
        pinned = sum(1 for e in index['skills'] if e.get('commit'))
        print(f'validate: {len(index["skills"])} entries, {pinned} pinned: ok')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
