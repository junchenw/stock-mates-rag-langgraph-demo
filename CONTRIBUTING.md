# Contributing

Thank you for looking. This repository is a **one-way export** of a private repository, so it works a little
differently from most open-source projects.

## Issues are welcome

- **Bug reports:** use the bug template. Include the command you ran, the exit code, the output with any keys,
  emails and local paths removed, your OS and Python version, and the `stockmates doctor` output.
- **Questions:** use the question template.
- **Security problems:** never open a public Issue; see [SECURITY.md](SECURITY.md).

Please don't paste API keys, `.env` contents or full reports with personal data into an Issue.

## Pull requests are not accepted

Every file here is overwritten by the next export from the private source, so a change merged here would be lost.
Instead:

1. Open an Issue describing the problem or the change.
2. If it is accepted, the fix is made in the private source.
3. It arrives here in the next sync, as one commit marked `Exported-From: <commit>`.

This applies to documentation fixes too; an Issue that quotes the wrong line is enough.

## Running it locally

See the [README](README.md#quickstart). The tests need no key and no network:

```sh
uv sync --locked --extra dev
uv run python -m pytest -q -p no:cacheprovider
```

Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
