# Security Policy

## Supported versions

Mutvera is pre-release software. Security fixes are applied to the current development
branch only.

## Reporting a vulnerability

Please do not open a public issue for a security problem.

Use the repository's private vulnerability reporting feature if it is available. If it
is not available, contact the maintainer directly through the repository owner's
published contact channel.

## Scope and trust model

Mutvera v0.1 is for trusted local projects only. A temporary copy and a subprocess are
not a sandbox. Project code runs with the current user's permissions. Mutvera does not
guarantee network, filesystem, process, or privilege isolation, and it does not support
arbitrary hostile or untrusted project code.
