"""The index tools: the schema and the rules around it, the frontmatter check, and the bump logic
against a fake GitHub (a release, no release, a followed branch, broken upstreams, unchanged
folders, an API that cannot be reached)."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import bump  # noqa: E402
import skillmeta  # noqa: E402

SKILL = '---\nname: {name}\ndescription: {description}\n{extra}---\nDo the thing.\n'


def skill_md(name='demo', description='Does the demo thing.', extra=''):
    return SKILL.format(name=name, description=description, extra=extra).encode()


def entry(name='demo', **fields):
    base = {'name': name, 'repo': 'acme/skills', 'path': f'skills/{name}', 'license': 'MIT',
            'harnesses': ['claude', 'codex'], 'tags': ['demo']}
    base.update(fields)
    return base


class FakeGitHub:
    """GitHub's API for a few repositories. commits: {repo: {sha: {path: bytes | ('link', target) |
    ('exec', bytes) | ('submodule',)}}}; refs: {repo: {ref: sha}}; releases: {repo: tag}."""

    def __init__(self, commits, refs, releases=None, default='main', down=False):
        self.commits, self.refs, self.releases, self.default, self.down = commits, refs, releases or {}, default, down
        self.trees, self.blobs, self.calls = {}, {}, []

    def _tree(self, files: dict) -> str:
        """Store the tree of `files` (nested by path) and return its id."""
        here, subdirs = [], {}
        for path, content in files.items():
            head, _, rest = path.partition('/')
            if rest:
                subdirs.setdefault(head, {})[rest] = content
            else:
                here.append((head, content))
        listing = []
        for name, content in here:
            if isinstance(content, tuple) and content[0] == 'submodule':
                listing.append({'path': name, 'mode': '160000', 'type': 'commit', 'sha': '1' * 40})
                continue
            mode, data = '100644', content
            if isinstance(content, tuple):
                mode, data = ('120000', content[1].encode()) if content[0] == 'link' else ('100755', content[1])
            sha = skillmeta.blob_sha1(data)
            self.blobs[sha] = data
            listing.append({'path': name, 'mode': mode, 'type': 'blob', 'sha': sha, 'size': len(data)})
        for name, sub in subdirs.items():
            listing.append({'path': name, 'mode': '040000', 'type': 'tree', 'sha': self._tree(sub)})
        tid = hashlib.sha1(json.dumps(listing, sort_keys=True).encode()).hexdigest()
        self.trees[tid] = listing
        return tid

    def _recursive(self, tid: str, prefix: str = '') -> list:
        out = []
        for item in self.trees[tid]:
            out.append(dict(item, path=prefix + item['path']))
            if item['type'] == 'tree':
                out += self._recursive(item['sha'], prefix + item['path'] + '/')
        return out

    def get(self, path, params=None):
        self.calls.append(path)
        if self.down:
            raise bump.ApiError(f'HTTP 503 for {path}')
        parts = path.strip('/').split('/')
        repo = '/'.join(parts[1:3])
        rest = parts[3:]
        if not rest:
            return {'default_branch': self.default}
        if rest == ['releases', 'latest']:
            if repo not in self.releases:
                raise bump.NotFound(path)
            return {'tag_name': self.releases[repo]}
        if rest[0] == 'commits':
            ref = '/'.join(rest[1:])
            sha = self.refs.get(repo, {}).get(ref)
            if sha is None:
                raise bump.NotFound(path)
            return {'sha': sha, 'commit': {'committer': {'date': '2026-12-01T10:00:00Z'}}}
        if rest[:2] == ['git', 'commits']:
            return {'tree': {'sha': self._tree(self.commits[repo][rest[2]])}}
        if rest[:2] == ['git', 'trees']:
            tid = rest[2]
            if params and params.get('recursive'):
                return {'tree': self._recursive(tid), 'truncated': False}
            return {'tree': self.trees[tid], 'truncated': False}
        if rest[:2] == ['git', 'blobs']:
            return {'content': base64.b64encode(self.blobs[rest[2]]).decode(), 'encoding': 'base64'}
        raise AssertionError(path)


A1, A2, A3 = 'a' * 40, 'b' * 40, 'c' * 40


class SchemaTests(unittest.TestCase):
    def index(self, *entries):
        return {'version': 1, 'skills': list(entries)}

    def test_the_committed_index_is_valid_and_canonical(self):
        done = subprocess.run([sys.executable, str(ROOT / 'tools' / 'validate.py')], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_a_new_entry_needs_only_what_a_contributor_knows(self):
        self.assertEqual(skillmeta.index_problems(self.index(entry())), [])

    def test_fields_are_checked(self):
        bad = entry(name='Bad Name', repo='nope', license='MIT License', harnesses=['vim'], tags=[], extra=1)
        problems = skillmeta.index_problems(self.index(bad))
        for word in ('$.skills[0].name', '$.skills[0].repo', '$.skills[0].license', '$.skills[0].harnesses[0]',
                     '$.skills[0].tags', 'unknown field extra'):
            self.assertTrue(any(word in p for p in problems), (word, problems))

    def test_rules_beyond_the_schema(self):
        pinned_without_skill_md = entry('b', commit=A1, files=[{'path': 'x.md', 'size': 1, 'sha1': A2}])
        unpinned_with_files = entry('c', files=[{'path': 'SKILL.md', 'size': 1, 'sha1': A2}])
        escaping = entry('d', commit=A1, files=[{'path': 'SKILL.md', 'size': 1, 'sha1': A2},
                                                {'path': '../x', 'size': 1, 'sha1': A3}])
        problems = skillmeta.index_problems(self.index(entry('z'), pinned_without_skill_md, unpinned_with_files,
                                                       escaping, entry('z')))
        text = '\n'.join(problems)
        for word in ('two entries', 'not sorted', 'SKILL.md among them', 'come with a commit', 'leaves the skill folder'):
            self.assertIn(word, text)
        self.assertIn('path must be', '\n'.join(skillmeta.index_problems(self.index(entry(path='../up')))))

    def test_validate_fix_sorts_and_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'index.json'
            path.write_text(json.dumps(self.index(entry('b'), entry('a'))))
            run = [sys.executable, str(ROOT / 'tools' / 'validate.py'), str(path)]
            self.assertEqual(subprocess.run(run, capture_output=True).returncode, 1)
            self.assertEqual(subprocess.run(run + ['--fix'], capture_output=True).returncode, 0)
            self.assertEqual([e['name'] for e in json.loads(path.read_text())['skills']], ['a', 'b'])
            self.assertEqual(path.read_text(), skillmeta.dump_index(json.loads(path.read_text())))


class FrontmatterTests(unittest.TestCase):
    def test_blob_sha1_is_gits(self):
        self.assertEqual(skillmeta.blob_sha1(b'hello\n'), 'ce013625030ba8dba906f756967f9e9ca394464a')

    def test_a_clean_frontmatter(self):
        text = '---\nname: ui\ndescription: >-\n  Folded\n  text.\nmetadata:\n  version: 1.2.0\n---\nBody\n'
        self.assertEqual(skillmeta.skill_meta(text), ('ui', 'Folded text.', '1.2.0', []))

    def test_what_a_strict_parser_rejects(self):
        for text in ('---\nname: ui\ndescription: Use it: now\n---\n', '---\nname: ui\n---\n', 'no frontmatter\n',
                     '---\nname: ui\ndescription: "open\n---\n'):
            self.assertTrue(skillmeta.skill_meta(text)[3], text)


class BumpTests(unittest.TestCase):
    def github(self, **kw):
        files = {'skills/demo/SKILL.md': skill_md(), 'skills/demo/scripts/run.py': ('exec', b'print(1)\n'),
                 'skills/other/SKILL.md': skill_md('other')}
        commits = {'acme/skills': {A1: files, A2: dict(files, **{'skills/demo/SKILL.md': skill_md(extra='version: 2.0.0\n')}),
                                   A3: dict(files, **{'README.md': b'unrelated change\n'})}}
        refs = {'acme/skills': {'main': A2, 'v1.0.0': A1, 'dev': A3}}
        return FakeGitHub(commits, refs, **kw)

    def test_a_new_entry_is_pinned_to_the_latest_release(self):
        status, new, note = bump.bump(self.github(releases={'acme/skills': 'v1.0.0'}), entry())
        self.assertEqual((status, new['commit'], new['version'], new['updated']), ('pinned', A1, 'v1.0.0', '2026-12-01'))
        self.assertEqual(new['description'], 'Does the demo thing.')
        self.assertEqual([f['path'] for f in new['files']], ['SKILL.md', 'scripts/run.py'])
        self.assertTrue(new['files'][1]['exec'])
        self.assertEqual(new['files'][0]['sha1'], skillmeta.blob_sha1(skill_md()))
        self.assertEqual(skillmeta.index_problems({'version': 1, 'skills': [new]}), [])

    def test_without_a_release_the_default_branch_and_the_frontmatter_version(self):
        status, new, _note = bump.bump(self.github(), entry())
        self.assertEqual((status, new['commit'], new['version']), ('pinned', A2, '2.0.0'))

    def test_a_ref_is_followed(self):
        status, new, _note = bump.bump(self.github(releases={'acme/skills': 'v1.0.0'}), entry(ref='dev'))
        self.assertEqual((status, new['commit']), ('pinned', A3))

    def test_a_changed_folder_is_bumped_and_an_unrelated_commit_is_not(self):
        gh = self.github(releases={'acme/skills': 'v1.0.0'})
        _s, pinned, _n = bump.bump(gh, entry())
        gh.refs['acme/skills']['main'] = A2
        gh.releases = {}
        status, new, note = bump.bump(gh, pinned)
        self.assertEqual((status, new['commit'], note), ('bumped', A2, 'v1.0.0 -> 2.0.0'))
        gh.refs['acme/skills']['main'] = A3   # only README.md changed: same files as A1
        status, kept, note = bump.bump(gh, pinned)
        self.assertEqual((status, kept['commit']), ('unchanged', A1))
        self.assertIn('same files', note)
        gh.refs['acme/skills']['main'] = A1
        self.assertEqual(bump.bump(gh, pinned)[0], 'unchanged')

    def test_broken_upstreams_stay_where_they_were(self):
        cases = {
            'gone': ({'skills/elsewhere/SKILL.md': skill_md()}, 'not in the repository'),
            'no SKILL.md': ({'skills/demo/README.md': b'x'}, 'no SKILL.md'),
            'bad frontmatter': ({'skills/demo/SKILL.md': b'---\nname: demo\ndescription: Use it: now\n---\n'},
                                '": " inside a value'),
            'renamed': ({'skills/demo/SKILL.md': skill_md('renamed')}, 'names the skill renamed'),
            'symlink': ({'skills/demo/SKILL.md': skill_md(), 'skills/demo/x': ('link', '../../etc')}, 'symlink'),
            'submodule': ({'skills/demo/SKILL.md': skill_md(), 'skills/demo/vendor': ('submodule',)}, 'submodule'),
        }
        old = dict(entry(), commit=A1, version='1.0.0', updated='2026-11-01',
                   files=[{'path': 'SKILL.md', 'size': 1, 'sha1': A3}])
        for label, (files, why) in cases.items():
            with self.subTest(label):
                gh = FakeGitHub({'acme/skills': {A2: files}}, {'acme/skills': {'main': A2}})
                status, new, note = bump.bump(gh, old)
                self.assertEqual(status, 'broken')
                self.assertIs(new, old)
                self.assertIn(why, note)

    def test_limits(self):
        many = {f'skills/demo/f{n}.txt': b'x' for n in range(skillmeta.MAX_FILES)}
        many['skills/demo/SKILL.md'] = skill_md()
        gh = FakeGitHub({'acme/skills': {A2: many}}, {'acme/skills': {'main': A2}})
        status, _new, note = bump.bump(gh, entry())
        self.assertEqual(status, 'broken')
        self.assertIn('over the limit', note)

    def test_a_missing_repository_is_broken_and_an_outage_is_an_error(self):
        self.assertEqual(bump.bump(FakeGitHub({}, {}), entry(repo='acme/gone'))[0], 'broken')
        status, new, note = bump.bump(self.github(down=True), entry())
        self.assertEqual(status, 'error')
        self.assertIn('503', note)

    def test_main_writes_the_index_report_and_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            index_path = tmp / 'index.json'
            index_path.write_text(skillmeta.dump_index({'version': 1, 'skills': [entry(), entry('gone')]}))
            gh = self.github(releases={'acme/skills': 'v1.0.0'})
            original = bump.GitHub
            bump.GitHub = lambda token=None: gh
            try:
                code = bump.main(['--index', str(index_path), '--write', '--report', str(tmp / 'r.md'),
                                  '--message', str(tmp / 'm.txt'), '--errors', str(tmp / 'e.txt')])
                strict = bump.main(['--index', str(index_path), '--strict', '--only', 'gone'])
            finally:
                bump.GitHub = original
            self.assertEqual((code, strict), (0, 1))
            saved = json.loads(index_path.read_text())
            self.assertEqual([e.get('commit') for e in saved['skills']], [A1, None])
            self.assertIn('| gone | broken |', (tmp / 'r.md').read_text())
            self.assertTrue((tmp / 'm.txt').read_text().startswith('chore(index): pinned demo\n'))
            self.assertEqual((tmp / 'e.txt').read_text(), '')
            self.assertEqual(index_path.read_text(), skillmeta.dump_index(saved))


if __name__ == '__main__':
    unittest.main()
