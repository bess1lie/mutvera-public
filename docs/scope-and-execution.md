# Scope validation and fixed execution (mutvera)

This document describes the scope file and the fixed pytest runner. It applies
to trusted local projects only. Mutvera does **not** sandbox code, does **not**
guarantee network isolation, and does not prove that the declared owner is the
owner of the project or has permission to test it.

## Trust Model A

- Mutvera supports **trusted local projects** that the user owns or is
  explicitly authorized to test.
- A temporary copy is **not** a security sandbox.
- `subprocess` is **not** a sandbox.
- Mutvera does not guarantee network, filesystem, process or privilege
  isolation.
- Project code executes with the current user's permissions.
- Mutvera core does not independently initiate outbound network requests;
  tests use in-process ASGI clients. This does not prevent project code from
  using the network.
- Arbitrary hostile repositories are unsupported. There is no Docker/Podman/
  bubblewrap integration in v0.1.

## Scope file format

Relative paths are resolved against the **directory containing the scope
file**, never against the current working directory. Paths are canonicalized
with `Path.resolve(strict=True)`.

```yaml
version: 1

authorization:
  approved: true          # must be exactly true
  owner: "Example Project"

project:
  root: "./examples/protected"     # must exist, be a directory, inside allowed_root
  allowed_root: "."                # must exist, be a directory
  project_id: "example-project"    # optional stable identifier used in reports

roles:
  signature_verifier: "app/security.py::verify_signature"
  timestamp_check: "app/security.py::check_timestamp"
  dedupe_claim: "app/store.py::claim_event"
  dedupe_key: "app/store.py::make_dedupe_key"

execution:
  timeout_seconds: 120     # 1..600
  max_copy_mb: 50          # 1..1024
```

### Validation rules

1. `version` must be exactly integer `1`.
2. `authorization.approved` must be exactly boolean `true`.
3. `authorization.owner` must be a non-blank string.
4. `project.root` and `project.allowed_root` must exist, be directories, and
   must not be the filesystem root or the current user's home directory
   itself.
5. `project.root` must remain inside `project.allowed_root` after canonical
   resolution.
6. `..` traversal and absolute paths cannot escape the allowed root.
7. Symlinks are resolved and must remain inside their respective root.
8. `project.project_id`, when set, must be a stable POSIX-style identifier:
   starts with a letter or digit, contains only letters, digits, `.`, `-`, `_`,
   or `/`, contains no `..`, no leading dots, and no backslashes. Absent a
   configured project_id, reports use the directory basename.
9. `roles.*` must use the `path/to/file.py::function` format. The file must
   exist inside `project.root`, parse as UTF-8 Python, and define the named
   function.
10. `execution.timeout_seconds` must be within `1..600`.
11. `execution.max_copy_mb` must be within `1..1024`.
12. Unexpected fields are rejected (strict models). Project code is never
    executed by scope validation.

The scope file is a **self-declaration** of authorization. It does not prove
ownership, permission, or safety of the project.

## Temporary project copy

`copy_project` duplicates only the authorized `project.root` into an empty
destination. It is data-management functionality, not a security sandbox.

- `.git`, `.hg`, `.svn`, `.venv`, `venv`, `__pycache__`, `node_modules`,
  `.pytest_cache`, `.ruff_cache`, `.mypy_cache`, `.tox`, `dist`, `build`,
  `.eggs`, `.idea`, `.vscode`, `*.egg-info/`, `*.pyc` and `*.pyo` are excluded.
- In-tree symlinks are resolved but **directories reached through a symlink
  are not descended into**. Symlinks resolving outside the project are
  rejected.
- `max_copy_mb` is enforced against the copied byte count.
- `shutil.copy2` preserves file modes where practical.
- `temporary_project_copy` removes the copy on success and on failure.
- The original tree is never modified; tests compare tree digests before and
  after.

Path validation is best-effort against concurrent filesystem changes. Trust
Model A assumes a trusted local project on a stable filesystem.

## Fixed runner

`run_fixed_pytest` executes only this command (no shell):

```text
<absolute sys.executable> -m pytest -q -p no:cacheprovider --junitxml <internal path> <validated test paths>
```

- `sys.executable` is resolved to an absolute path.
- `subprocess` argument arrays are used; `shell=False`.
- `cwd` is the authorized project directory (usually a temporary copy).
- Test paths are validated to be `.py` files or directories inside the project;
  paths starting with `-`, traversal or symlink escapes are rejected.
- The JUnit XML path is generated internally.
- The bounded timeout comes from the validated scope.
- On timeout the whole child process group is terminated where the platform
  supports it (POSIX `killpg`, `start_new_session=True`). Process-group
  termination is not a security sandbox.
- stdout/stderr are captured, redacted and truncated.

### Child environment allowlist (constructed from scratch)

| Variable | Value |
|---|---|
| `PATH` | absolute dir of the resolved `sys.executable` + `/usr/local/bin:/usr/bin:/bin` |
| `HOME` | temporary execution directory |
| `TMPDIR` | `HOME/tmp` |
| `LANG`, `LC_ALL` | `C.UTF-8` |
| `TZ` | `UTC` |
| `PYTHONNOUSERSITE` | `1` |
| `PYTHONDONTWRITEBYTECODE` | `1` |
| `PYTHONIOENCODING` | `utf-8` |
| `PYTHONPATH` | the authorized project directory |
| `PROOFIX_CONFIG_JSON` | only when the caller explicitly supplies it; never inherited |

No other `PROOFIX_*` variable and no parent secret is inherited. The child
environment is never printed in reports.

### Status classification

| Status | Meaning |
|---|---|
| `PASS` | exit code 0 |
| `TEST_FAILURE` | JUnit contains assertion failures (`<failure>`), or exit code 1 |
| `IMPORT_ERROR` | outcome text/XML indicates `ImportError`/`ModuleNotFoundError` |
| `COLLECTION_ERROR` | collection failure, no tests collected, or exit code 2/5 |
| `TIMEOUT` | timeout exceeded; child process group terminated |
| `RUNNER_ERROR` | everything else, including fixture/error-phase failures and unreadable JUnit |

Not every non-zero exit code is an assertion failure.

### Limitations

- JUnit parsing classifies common pytest outcomes; exotic error phases can
  still map to `RUNNER_ERROR`.
- The temporary copy is not a sandbox. Project code runs with the current
  user's permissions.
- No network isolation is guaranteed or claimed.
- Passing the runner says nothing about the security of the project itself.
