# Security Policy

Dedupe moves files to the Trash, so a bug that could trash the wrong file is treated as a security problem.

## Reporting a vulnerability

**Do not open a public issue.** Report it privately through [GitHub's private vulnerability reporting](https://github.com/codeundefinedhq/dedupe/security/advisories/new).

Include what you did, what happened, and the files or folder layout needed to reproduce it (with private names left out). You'll get a reply within a week.

## Supported versions

Only the latest version on `main` gets fixes.

## What counts

- Any way a file can reach the Trash without being ticked by the user or by the auto-tick rule.
- Any way the re-check before trashing can be skipped or fooled.
- A crafted file or folder name that makes the scanner or the app run commands or read outside the scanned folder.
