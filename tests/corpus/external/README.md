# External deck corpus

<!-- TODO(docs): wording -->

Public test presentations from Apache POI, LibreOffice and the Open XML SDK, pinned by commit
in `manifest.toml` (licences: `NOTICE.md`). Not part of any test lane or gate yet.

```bash
uv run python scripts/fetch_external_corpus.py            # download into <source>/ (gitignored)
uv run python scripts/fetch_external_corpus.py --verify   # check hashes, offline
uv run python scripts/oracle_envs.py oracle               # needed by --update
uv run python scripts/fetch_external_corpus.py --update   # rewrite the manifest and screen again
```

**Untrusted files**, including fuzzer outputs and CVE reproducers. Do not open them in an office
application. Run Python that reads them with `-I`, as a watched child process.

Manifest, per file:

- `screen`: python-pptx 1.0.2 result: `ok` (counts; `shapes` includes group members; `media`
  means an audio or video part), `python_pptx_error`, `timeout`, `memory`, `not_a_zip`
  (includes damaged ZIPs) or `zip_bomb_guard`.
- `traits`: read from the ZIP and XML, not through python-pptx. `video` and `audio` are
  embedded; `linked_media` is external. Definitions: `scripts/screen_external_deck.py`.
- `unread_parts`: XML parts the trait scan could not parse.
