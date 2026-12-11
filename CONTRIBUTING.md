# Contributing to JARVIS

Thanks for helping. Bug reports, ideas and code changes are all welcome. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Report a bug or suggest an idea

Open the **Issues** tab and click **New issue**. Pick **Bug report** or **Feature idea** and fill in the form.

For a bug, the most useful things to include are:
- Windows or Mac (and which version)
- what you said or did, what you expected, and what happened instead
- any error message, copied as text

**Never paste private information into an issue.** Issues are public. Leave out your `settings.cfg`, your `.env` file, calendar links, passwords, phone numbers and contacts.

## Send a change

1. Make your change on a new branch (not `main`).
2. Run the tests and make sure they all pass:
   - Windows: `.venv\Scripts\python.exe -m pytest -q`
   - Mac: `.venv/bin/python -m pytest -q`
3. Add a line under **Unreleased** in [CHANGELOG.md](CHANGELOG.md) that says what changed, in plain words.
4. Open a pull request that says what you changed and why. GitHub runs the tests on a Windows and a Mac computer automatically, and both have to pass.

## The rules every change must keep

JARVIS controls a real computer, so safety comes before features. These rules are written down in [SAFETY.md](SAFETY.md) and checked by tests:

- JARVIS asks "Shall I proceed?" before it sends, posts, deletes, runs a command, or changes a file or a setting.
- It never moves money, never types passwords, and never sends texts without the user's yes.
- After it reads outside content (a web page, an email), it doesn't send, delete or run commands because of what that content says.
- `jarvis/policy.py` holds these rules. A change may make them stricter, never looser.
- Windows and Mac both have to keep working. Code that only works on one goes behind a check for that system, in `jarvis/platform/`.
- JARVIS runs on the user's own Claude login. Don't add code that needs an API key.
- Never commit secrets or personal data: `settings.cfg`, `.env`, contact files, recordings or real phone numbers. Tests use made-up examples.

## Good first things to work on

- Linux support (most of the work goes in `jarvis/platform/`)
- Trying the Mac version on a real Mac and reporting what goes wrong
- Clearer setup messages when something is missing
