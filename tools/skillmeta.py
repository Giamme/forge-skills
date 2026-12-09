"""What the index tools share: the index's own format, a small JSON Schema validator, the YAML subset
a skill's frontmatter uses, and git's blob hash. Standard library only (Python 3.9+), so the
workflows need nothing installed.

The frontmatter parser is kept in step with forge's scripts/forge_skills.py: what it calls a problem
is what a strict YAML parser (codex's, opencode's) rejects, so an entry the index accepts loads on
every harness it names."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / 'index.json'
SCHEMA = ROOT / 'schema' / 'index.schema.json'
HARNESSES = ('claude', 'openclaude', 'codex', 'opencode', 'antigravity', 'grok')
MAX_FILES = 500
MAX_BYTES = 20 << 20
DESCRIPTION_MAX = 1024
# The order an entry's keys are written in; files go last, one per line.
ORDER = ('name', 'description', 'repo', 'path', 'ref', 'homepage', 'license', 'harnesses', 'tags', 'version',
         'commit', 'updated', 'files')


# --- the index ------------------------------------------------------------------------------

def load_index(path: Path = INDEX) -> dict:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def dump_index(index: dict) -> str:
    """The index as it is committed: two-space indent, an entry's keys in ORDER, a file per line."""
    out = ['{', f'  "version": {json.dumps(index["version"])},', '  "skills": [']
    skills = index['skills']
    for i, entry in enumerate(skills):
        out.append('    {')
        keys = [k for k in ORDER if k in entry] + sorted(k for k in entry if k not in ORDER)
        for j, key in enumerate(keys):
            comma = ',' if j < len(keys) - 1 else ''
            value = entry[key]
            if key == 'files' and value:
                out.append('      "files": [')
                for n, item in enumerate(value):
                    out.append('        ' + json.dumps(item, ensure_ascii=False) + (',' if n < len(value) - 1 else ''))
                out.append('      ]' + comma)
            else:
                out.append(f'      {json.dumps(key)}: {json.dumps(value, ensure_ascii=False)}{comma}')
        out.append('    }' + (',' if i < len(skills) - 1 else ''))
    out += ['  ]', '}']
    return '\n'.join(out) + '\n'


def safe_path(path: str) -> bool:
    """A relative path that stays inside its folder: no absolute path, drive, backslash or `..`."""
    if not path or path.startswith('/') or '\\' in path or re.match(r'^[A-Za-z]:', path):
        return False
    return all(part not in ('', '.', '..') for part in path.split('/'))


def index_problems(index: dict, schema: dict | None = None) -> list:
    """Everything wrong with an index: the schema, then the rules a schema cannot say."""
    schema = schema if schema is not None else json.loads(SCHEMA.read_text(encoding='utf-8'))
    problems = validate(index, schema)
    if problems:
        return problems
    names = [e['name'] for e in index['skills']]
    seen = set()
    for name in names:
        if name in seen:
            problems.append(f'{name}: two entries with this name')
        seen.add(name)
    if names != sorted(names):
        problems.append('the entries are not sorted by name')
    for entry in index['skills']:
        name = entry['name']
        if entry['path'] != '.' and not safe_path(entry['path']):
            problems.append(f'{name}: path must be a relative path inside the repository, or .')
        files = entry.get('files') or []
        if entry.get('commit'):
            if not any(f['path'] == 'SKILL.md' for f in files):
                problems.append(f'{name}: a pinned entry lists its files, SKILL.md among them')
        elif files or entry.get('version') or entry.get('updated'):
            problems.append(f'{name}: files, version and updated come with a commit (the bump workflow writes them)')
        paths = [f['path'] for f in files]
        if len(set(paths)) != len(paths):
            problems.append(f'{name}: a file listed twice')
        for item in files:
            if not safe_path(item['path']):
                problems.append(f'{name}: file path {item["path"]!r} leaves the skill folder')
        if sum(f['size'] for f in files) > MAX_BYTES:
            problems.append(f'{name}: over {MAX_BYTES >> 20} MB')
    return problems


# --- a JSON Schema subset -------------------------------------------------------------------
# What schema/index.schema.json uses: type, const, enum, pattern, min/maxLength, minimum,
# required, properties, additionalProperties: false, items, min/maxItems, uniqueItems, $ref to #/$defs.

_TYPES = {'string': str, 'integer': int, 'boolean': bool, 'array': list, 'object': dict, 'null': type(None)}


def _is(value, name: str) -> bool:
    if name == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if name == 'number':
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[name])


def validate(value, schema: dict, root: dict | None = None, where: str = '$') -> list:
    root = root if root is not None else schema
    if '$ref' in schema:
        ref = schema['$ref']
        if not ref.startswith('#/'):
            return [f'{where}: unsupported $ref {ref}']
        target = root
        for part in ref[2:].split('/'):
            target = target[part]
        return validate(value, target, root, where)
    problems = []
    kinds = schema.get('type')
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not any(_is(value, k) for k in kinds):
            return [f'{where}: should be {" or ".join(kinds)}']
    if 'const' in schema and value != schema['const']:
        problems.append(f'{where}: should be {json.dumps(schema["const"])}')
    if 'enum' in schema and value not in schema['enum']:
        problems.append(f'{where}: should be one of {", ".join(map(str, schema["enum"]))}')
    if isinstance(value, str):
        if 'pattern' in schema and not re.search(schema['pattern'], value):
            problems.append(f'{where}: {value!r} does not match {schema["pattern"]}')
        if len(value) < schema.get('minLength', 0):
            problems.append(f'{where}: shorter than {schema["minLength"]}')
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            problems.append(f'{where}: longer than {schema["maxLength"]}')
    if _is(value, 'number') and 'minimum' in schema and value < schema['minimum']:
        problems.append(f'{where}: below {schema["minimum"]}')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0):
            problems.append(f'{where}: fewer than {schema["minItems"]} items')
        if 'maxItems' in schema and len(value) > schema['maxItems']:
            problems.append(f'{where}: more than {schema["maxItems"]} items')
        if schema.get('uniqueItems'):
            keys = [json.dumps(v, sort_keys=True) for v in value]
            if len(set(keys)) != len(keys):
                problems.append(f'{where}: items repeat')
        if 'items' in schema:
            for n, item in enumerate(value):
                problems += validate(item, schema['items'], root, f'{where}[{n}]')
    if isinstance(value, dict):
        for key in schema.get('required', []):
            if key not in value:
                problems.append(f'{where}: missing {key}')
        props = schema.get('properties', {})
        if schema.get('additionalProperties') is False:
            for key in value:
                if key not in props:
                    problems.append(f'{where}: unknown field {key}')
        for key, sub in props.items():
            if key in value:
                problems += validate(value[key], sub, root, f'{where}.{key}')
    return problems


# --- git ------------------------------------------------------------------------------------

def blob_sha1(data: bytes) -> str:
    """git's blob id: what `git hash-object` prints and what a tree lists for the file."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


# --- SKILL.md frontmatter (the YAML subset; kept in step with forge's forge_skills.py) --------

def split_frontmatter(text: str):
    """(frontmatter text or None, problem or None)."""
    lines = text.lstrip('﻿').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    if not lines or lines[0].rstrip() != '---':
        return None, 'SKILL.md does not open with a --- frontmatter line'
    for i in range(1, len(lines)):
        if lines[i].rstrip() in ('---', '...'):
            return '\n'.join(lines[1:i]), None
    return None, 'the frontmatter has no closing --- line'


_KEY = re.compile(r'''^("[^"]*"|'[^']*'|[^\s#:'"\-?|>{}\[\],&*!%@`][^:]*?|-[^\s:][^:]*?)\s*:(?=\s|$)(.*)$''')


def _strip_comment(value: str) -> str:
    return re.split(r'\s+#', value, maxsplit=1)[0].rstrip()


def _dedent(lines: list) -> list:
    widths = [len(x) - len(x.lstrip()) for x in lines if x.strip()]
    cut = min(widths) if widths else 0
    return [x[cut:] if x.strip() else '' for x in lines]


def _fold(lines: list) -> str:
    out, para = [], []
    for line in lines:
        if line.strip():
            para.append(line.strip())
            continue
        if para:
            out.append(' '.join(para))
            para = []
        out.append('')
    if para:
        out.append(' '.join(para))
    return '\n'.join(out).strip()


def _close_quote(text: str, quote: str) -> int:
    i = 1
    while i < len(text):
        c = text[i]
        if quote == '"' and c == '\\':
            i += 2
            continue
        if c == quote:
            if quote == "'" and text[i + 1:i + 2] == "'":
                i += 2
                continue
            return i
        i += 1
    return -1


def _unescape(text: str) -> str:
    table = {'n': '\n', 't': '\t', '"': '"', '\\': '\\', '/': '/', '0': '\0', ' ': ' '}
    return re.sub(r'\\(.)', lambda m: table.get(m.group(1), '\\' + m.group(1)), text)


def _plain_problems(value: str, where: str) -> list:
    problems = []
    if ': ' in value or value.endswith(':'):
        problems.append(f'{where}: ": " inside a value that is not quoted')
    if value[:1] in ('@', '`'):
        problems.append(f'{where}: a value that is not quoted cannot start with {value[0]}')
    if value[:1] == '*':
        problems.append(f'{where}: a value that is not quoted cannot start with * (an alias)')
    if value.startswith('- '):
        problems.append(f'{where}: a list item where a value belongs')
    return problems


def _value(rest: str, block: list, where: str):
    problems = []
    if rest[:1] in ('|', '>'):
        if not re.match(r'^[|>][-+0-9]*\s*(#.*)?$', rest):
            problems.append(f'{where}: a block value header that is not | or >')
        lines = _dedent(block)
        text = '\n'.join(lines).strip() if rest[0] == '|' else _fold(lines)
        return text, problems
    if not rest or rest.startswith('#'):
        items = [x for x in block if x.strip() and not x.strip().startswith('#')]
        if not items:
            return None, problems
        if items[0].strip().startswith('-'):
            values = []
            for line in items:
                text = line.strip()
                if text.startswith('-'):
                    values.append(_scalar(text[1:].strip(), where, problems))
                elif values:
                    values[-1] = f'{values[-1]} {text}'
            return values, problems
        sub, sub_problems = parse_frontmatter('\n'.join(_dedent(block)), where + ' >')
        return sub, problems + sub_problems
    return _scalar(rest, where, problems, block), problems


def _scalar(rest: str, where: str, problems: list, block: list = ()):
    if rest[:1] in ('"', "'"):
        quote = rest[0]
        joined = ' '.join([rest] + [x.strip() for x in block])
        end = _close_quote(joined, quote)
        if end < 0:
            problems.append(f'{where}: a quoted value that is never closed')
            return joined[1:]
        tail = joined[end + 1:].strip()
        if tail and not tail.startswith('#'):
            problems.append(f'{where}: text after the closing quote')
        inner = joined[1:end]
        return inner.replace("''", "'") if quote == "'" else _unescape(inner)
    if rest[:1] in ('[', '{'):
        closer = ']' if rest[0] == '[' else '}'
        joined = _strip_comment(' '.join([rest] + [x.strip() for x in block]))
        if not joined.endswith(closer):
            problems.append(f'{where}: a [ or {{ value that is not closed')
            return joined
        inner = joined[1:-1]
        if rest[0] == '[':
            return [x.strip().strip('"\'') for x in inner.split(',') if x.strip()]
        return joined
    value = _strip_comment(rest)
    problems.extend(_plain_problems(value, where))
    for line in block:
        text = line.strip()
        if not text or text.startswith('#'):
            continue
        text = _strip_comment(text)
        problems.extend(_plain_problems(text, where))
        value = f'{value} {text}'
    if value in ('', '~', 'null', 'Null', 'NULL'):
        return None
    return value


def parse_frontmatter(text: str, where: str = 'frontmatter'):
    """(data, problems) for the YAML subset a skill's frontmatter uses; the problems are what a strict
    YAML parser rejects."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    data, problems = {}, []
    i, count = 0, len(lines)
    while i < count:
        line = lines[i]
        if not line.strip() or line.strip().startswith('#'):
            i += 1
            continue
        if line[:1] in (' ', '\t'):
            problems.append(f'{where} line {i + 1}: an indented line outside a value')
            i += 1
            continue
        match = _KEY.match(line)
        if not match:
            problems.append(f'{where} line {i + 1}: not a "key: value" line')
            i += 1
            continue
        key = match.group(1).strip()
        if key[:1] in ('"', "'"):
            key = key[1:-1]
        if key in data:
            problems.append(f'{where} line {i + 1}: the key "{key}" twice')
        j = i + 1
        while j < count and (not lines[j].strip() or lines[j][:1] in (' ', '\t')):
            j += 1
        end = j
        while end > i + 1 and not lines[end - 1].strip():
            end -= 1
        block = lines[i + 1:end]
        if any('\t' in x[:len(x) - len(x.lstrip())] for x in block):
            problems.append(f'{where} line {i + 2}: a tab in the indentation')
        data[key], found = _value(match.group(2).strip(), block, f'{where} line {i + 1}')
        problems.extend(found)
        i = j
    return data, problems


def skill_meta(text: str) -> tuple:
    """(name, description, version, problems) of a SKILL.md's text."""
    front, problem = split_frontmatter(text)
    if problem:
        return None, None, None, [problem]
    data, problems = parse_frontmatter(front)
    name = data.get('name') if isinstance(data.get('name'), str) else None
    description = data.get('description') if isinstance(data.get('description'), str) else None
    meta = data.get('metadata') if isinstance(data.get('metadata'), dict) else {}
    version = data.get('version') if isinstance(data.get('version'), str) else meta.get('version')
    if not name:
        problems.append('the frontmatter has no name')
    if not description:
        problems.append('the frontmatter has no description')
    return name, description, version if isinstance(version, str) else None, problems
