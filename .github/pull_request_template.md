## What this changes

<!-- In a sentence or two: what does this do, and why? -->

## How I checked it

<!-- What you tried by hand, for example "said 'Hey Jarvis, open Notes' on Windows". -->

## Checklist

- [ ] All tests pass on my computer (`python -m pytest -q`)
- [ ] New behavior has a test
- [ ] Safety rules are kept: JARVIS still asks before sending, deleting, running commands or changing settings ([SAFETY.md](../SAFETY.md))
- [ ] `jarvis/policy.py` is only made stricter, never looser (or not touched)
- [ ] Works on both Windows and Mac, or the code only runs on the system it's for
- [ ] No secrets or personal data: no `settings.cfg`, `.env`, real phone numbers, contacts or calendar links
