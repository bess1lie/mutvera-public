# Safety model

## Trust model

Mutvera v0.1 is for **trusted local projects only**. The user must own the
project or have explicit authorization to test it. Arbitrary hostile or
untrusted project code is unsupported.

## What Mutvera does and does not do

- Mutvera core **does not initiate outbound network requests**. Tests use only
  an in-process ASGI client. This does **not** technically prevent project code
  from using the network.
- Mutvera core makes **no LLM/API calls**. AI runs outside Mutvera.
- Mutvera does not accept arbitrary shell commands and never uses `shell=True`.
- Only the fixed pytest runner is supported. The runner builds a single fixed
  command from the absolute `sys.executable` plus validated pytest arguments.
- Child processes run with a strict environment allowlist and absolute
  `sys.executable`, preserving virtualenv context.
- All mutations and test execution operate on a **temporary copy**. The original
  project tree is never modified. Pre-run and post-run tree digests are recorded
  and compared.
- Every execution requires a valid scope file. Paths are resolved and must
  remain under the configured authorized root. Traversal and symlinks escaping
  the root are rejected.

## What Mutvera does not guarantee

- Mutvera is **not a sandbox** and provides no guaranteed network, filesystem,
  process, or privilege isolation.
- Submitted or fixture code runs with the current user's permissions.
- Review metadata and submitted code before running them; do not treat arbitrary
  submissions as safely contained.
- Mutvera does not validate credentials against providers and does not read
  production secrets from the environment. Only synthetic test secrets such as
  `mutvera-demo-secret-not-real` are used in bundled fixtures.

## Secrets and redaction

- Key-like values and long credential strings are redacted in captured runner
  output and in the redacted function source emitted by `mutvera context`.
- Never print secret values in reports.

## Defensive use only

- No remote-host scanning, exploit payloads, or third-party system requests.
- Mutvera emits context for coding agents and verifies results deterministically;
  it does not attack anything.
