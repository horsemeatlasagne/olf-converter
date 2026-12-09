# olf-converter: implementation handoff

**Date:** 2026-12-08

## User request

Two changes were requested:

1. Make Markdown the default output format (`--format md`).
2. Cache the LLM correction pass, preferably per page, so repeated runs reuse correction results when the relevant inputs have not changed.

The user also authorized a live run against `data/specialcase` using the repository virtual environment.

## Changes made

### Markdown default

`olfconv/cli.py` now defaults the `--format` argument to `md`:

```python
p.add_argument(
    "--format",
    choices=["pdf", "md", "both", "assets"],
    default="md",
    ...,
)
```

Explicit format choices remain available. `--llm` remains opt-in and `--no-llm` remains an explicit way to keep correction disabled.

`docs/SPEC.md` and `docs/USAGE.md` were updated to describe Markdown as the default output and PDF as an explicit choice.

The parser was checked with the repository venv:

```text
md False
```

That is the result of parsing an input with no format or LLM flags: `format == "md"` and `use_llm == False`.

### LLM correction cache

`olfconv/mdpath.py` now persists correction results under the work directory:

```text
<workdir>/.correction-cache/pages/<sha256>.json
<workdir>/.correction-cache/heading/<sha256>.json
```

Per-page cache keys include:

- a cache schema/version marker,
- `LLM_BASE_URL`,
- `LLM_API_KEY`,
- `LLM_MODEL`,
- the page PNG bytes,
- the page Markdown text.

The whole-document heading pass has a separate key based on the corrected document text and LLM settings. If a page changes, its page cache key changes. If the ordered corrected document changes, the heading-pass key changes.

Cache writes use a temporary file followed by `Path.replace()`. Invalid or malformed entries are ignored and cause a fresh model call. Cached entries preserve both corrected Markdown and the figure-reference validator's dropped-reference metadata.

Cache-hit logging looks like:

```text
page_000.png: correction cache hit
heading pass: correction cache hit
```

The cache implementation does not cache failed requests.

## Tests

The repository virtual environment was used:

```sh
.venv/bin/python -m unittest discover -q
```

Result:

```text
Ran 88 tests in 18.126s
OK
```

The tests include correction-cache reuse across two identical conversions. That test verified that the per-page correction and whole-document heading pass each ran once even though the conversion was run twice with the same workdir.

## Live run

The available fixture is:

```text
data/specialcase/26_12_04.olf
data/specialcase/26_12_04.work/
```

The existing workdir produced a MinerU cache hit:

```text
MinerU cache hit (data/specialcase/26_12_04.work/result); skipping upload/poll/download
```

The live command was run with the repository venv:

```sh
.venv/bin/python -m olfconv data/specialcase/26_12_04.olf --llm --no-pii-strip
```

The correction call did not complete because the configured LLM endpoint was unreachable from the execution environment:

```text
LLM network error: <urlopen error [Errno 1] Operation not permitted>
```

A retry with escalation was also attempted, but it did not produce a successful correction result within the available run window. No API key or secret was included in this report.

## Next agent checklist

1. Inspect `git status` and preserve the existing uncommitted work.
2. Review the exact `--llm` wording in `olfconv/cli.py`; the original user message contained garbled text resembling `--11m` / `1lm` and `{on, off}`. Do not rename the flag without confirming the intended behavior from the source.
3. Run the live command from an environment that can reach the configured LLM endpoint.
4. Run the command twice with the same workdir and verify that the second run emits correction-cache hits and does not call the model.
5. If needed, add an integration assertion that changing one page invalidates only that page's correction cache while unchanged pages remain cache hits.
