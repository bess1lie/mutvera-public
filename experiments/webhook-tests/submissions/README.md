# External submissions

This directory is empty by design. External agents place their submissions
here as the experiment unfolds.

Layout:

```text
submissions/<agent>/<run>/
    metadata.json
    tests/
        test_<agent>_security.py
```

The harness discovers every submission under this directory. See
`../README.md` for the full workflow.
