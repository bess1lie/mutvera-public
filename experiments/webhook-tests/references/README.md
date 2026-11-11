# Reference submissions

These are **internal self-test fixtures**. They are not part of the
experiment and they must not be shown to participating agents.

| Directory | Role |
|---|---|
| `reference-weak/` | Minimal valid suite: happy path and re-delivery only —
  intentionally does not detect security defects. |
| `reference-strong/` | Full security regression coverage implemented as
  stand-alone pytest tests, independent of proofix. |

Bundled hash contract in `../HASHES.json` guarantees every run evaluates
identical inputs.

Do not modify these references unless you also regenerate `HASHES.json`.
