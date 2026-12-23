# Adding a skill

Thanks for helping. The index points at skills that live in their own repositories, so adding one is
one entry in `index.json` and a pull request.

## What the index takes

- A public GitHub repository with the skill in one folder, holding a `SKILL.md` whose frontmatter has a
  `name` (lowercase letters, digits and `-`, the same as the entry's) and a `description`, and parses as
  strict YAML (quote any value that contains `: `).
- An open license that lets people install and use the skill, named in the entry as an SPDX expression
  (`MIT`, `Apache-2.0`, `MIT OR Apache-2.0`).
- At most 500 files and 20 MB in the folder, with no symlinks or submodules.
- Nothing that has to run at install time. A skill may ship scripts for the agent to run when it uses
  the skill; forge never runs them while installing.
- One skill per entry, and a name no other entry has.

## Steps

1. Add the entry to `index.json`, keeping the entries sorted by name. Write only these fields; the
   workflow fills in the rest:

   ```json
   {
     "name": "my-skill",
     "repo": "owner/repository",
     "path": "skills/my-skill",
     "license": "MIT",
     "harnesses": ["claude", "openclaude", "codex", "opencode", "antigravity", "grok"],
     "tags": ["testing"]
   }
   ```

   `path` is the folder holding `SKILL.md` (`.` when it is the repository's root). Add `"ref": "branch"`
   only to follow a branch instead of the latest release (or the default branch when the repository has
   no releases), and `"homepage"` when the skill has a page of its own. List in `harnesses` the agent CLIs
   the skill is meant for: a skill that is only a `SKILL.md` works on all six.

2. Check it:

   ```bash
   python3 tools/validate.py --fix               # sorts and formats; then checks
   python3 tools/bump.py --only my-skill         # resolves it upstream; writes nothing without --write
   python3 -m unittest discover -s tests
   ```

   `tools/bump.py` reads GitHub's API without a token too (60 requests an hour); set `GH_TOKEN` for more.

3. Open a pull request. Its check runs the same steps on GitHub. Once it is merged, the bump workflow
   pins the entry to a commit and lists its files.

## Adding a dashboard extension

`extensions.json` takes extensions of forge's dashboard app (`forge dash`): a folder of a public GitHub
repository with a `forge-extension.json` that `forge dash ext check FOLDER` finds nothing wrong with, under
an open license.

1. Add the entry, with these fields and no other (`"ref": "branch"` follows a branch, `"homepage"` names a
   page about it):

   ```json
   {
     "id": "my-extension",
     "repo": "owner/repository",
     "path": "extensions/my-extension",
     "license": "MIT",
     "tags": ["testing"]
   }
   ```

   `license` is the extension's own. A model it brings has another one, named in the manifest and shown
   beside its size.

2. Check it, then open a pull request:

   ```bash
   python3 tools/extensions.py validate --fix             # sorts and formats; then checks
   python3 tools/extensions.py bump --only my-extension   # resolves it upstream; writes nothing without --write
   python3 -m unittest discover -s tests
   ```

## Changing or removing an entry

Change `repo`, `path`, `ref`, `license`, `harnesses`, `tags` or `homepage` by hand; when the skill moved,
also delete `commit`, `version`, `updated`, `description` and `files` so the workflow pins it again. To
remove a skill, delete its entry; forge keeps installed copies until their owners run `forge skills
remove`.

## The tools

| File | Does |
|---|---|
| `tools/skillmeta.py` | the index format, the schema check, the frontmatter parser (the YAML subset skills use, as forge reads it) and git's blob id |
| `tools/validate.py` | the index against `schema/index.schema.json` and the rules a schema cannot say |
| `tools/bump.py` | moves entries to their upstream's newest version; see its `--help` |
| `tools/extensions.py` | the same two for `extensions.json`: `validate` and `bump` |

They use the Python standard library only (3.9 or later).
