# kindle-obsidian-sync

Sync **reading progress** and **highlights** from a USB-connected Kindle into
Obsidian book notes, including sideloaded books that never touched Amazon's
cloud (MOBI, AZW3, KFX, PDF).

- Progress comes from the sidecar files the Kindle keeps next to each book
  (`*.sdr/*.mbs`, `*.yjf`, `*.yjr`, `*.pdt`, `StartActions`/`EndActions`).
- Highlights and notes come from `documents/My Clippings.txt`.
- Notes are edited **additively**: frontmatter is edited line by line (no YAML
  re-serialization), and new content is only appended to two sections. Nothing
  is ever deleted. Re-running is idempotent.
- Written for the [Bookshelf](https://github.com/weph/obsidian-bookshelf)
  plugin's `Reading Journey` format, but works with any notes.
- Python 3.9+, standard library only. Read-only on the Kindle.

## Install

```bash
git clone https://github.com/<you>/kindle-obsidian-sync.git
cd kindle-obsidian-sync
./install.sh          # links ~/.local/bin/kindle-sync and the Claude skill
```

Edit `~/.config/kindle-obsidian-sync/config.json`:

```json
{
  "kindle_root": "/Volumes/Kindle",
  "vault": "/path/to/your/ObsidianVault",
  "books_dir": "Books",
  "new_note_properties": {"status": "to-read"}
}
```

Every key can also come from the environment (`KINDLE_SYNC_KINDLE`,
`KINDLE_SYNC_VAULT`, `KINDLE_SYNC_BOOKS_DIR`, `KINDLE_SYNC_STATE`,
`KINDLE_SYNC_CONFIG`) or CLI flags (`--kindle`, `--vault`, `--books-dir`,
`--state`). See `config.example.json` for all options.

## Use

```bash
kindle-sync scan                 # JSON: books, progress, highlight counts
kindle-sync sync --dry-run       # what would change
kindle-sync sync                 # write notes + remember what was synced
kindle-sync pages [--dry-run]    # fill empty `pages` in every book note
kindle-sync covers [--dry-run]   # fill empty `cover` from Open Library
kindle-sync status               # what was synced before
```

## What it writes

| Where | What |
| --- | --- |
| frontmatter | `kindle-progress`, `kindle-lastRead`, `kindle-page` (MOBI/PDF), `pages` if empty and known, `kindle-title` on new notes |
| `## Reading Journey` | `- YYYY-MM-DD: Started`, `- YYYY-MM-DD: NN%`, `- YYYY-MM-DD: Finished` (≥ 99 %) |
| `## Kindle Highlights` | each new highlight as a quote with page, location, date and a block ID `^kh-<id>` |

### Page counts

`pages` is never overwritten. When empty it is filled, in this order, from the
Kindle (store books report their real page count), Google Books (only with an
API key in `google_books_api_key` or `GOOGLE_BOOKS_API_KEY`; the anonymous
quota is usually zero), Open Library by ISBN, and Open Library search by title
and author. Open Library's number is the median across editions, so it can
differ from your edition. Lookups are cached in the state file; misses are
retried after 30 days or with `kindle-sync pages --retry`. `sync` runs this
automatically (`lookup_pages: false` turns it off).

### Covers

`cover` is never overwritten (nor filled when `localCover` is set). When empty
it is filled from, in order: the Amazon cover URL the Kindle recorded for store
books, the Kindle's own cover thumbnail (copied into `covers_dir` inside the
vault, so sideloaded books get their exact edition's cover), and Open Library
by ISBN or title + author. `sync` does this automatically
(`fill_covers: false` turns it off); `kindle-sync covers` uses Open Library
only, without the Kindle.

Matching a book to a note uses `kindle-asin`, `kindle-title`, `title` and the
file name, plus an author check. Books without a note get one created
(`create_missing`) when they have highlights or at least
`min_percent_new_note` % progress.

A highlight is skipped if its ID is already in the state file, its block ID is
in the note, or its text already appears in the note (for example from the
Kindle Highlights community plugin).

## State

`~/.local/state/kindle-obsidian-sync/state.json` records, per book, the note it
maps to, the last position/percent/date and the highlight IDs already written.
It lives outside the repository and outside the vault.

## Claude Code skill

`skills/kindle-obsidian-sync/SKILL.md` teaches Claude to check the device,
read the state, dry-run, sync and report. `install.sh` links it into
`~/.claude/skills/`.

## Limitations

- KFX percent is position ÷ end-of-reading position, close to the device's
  number but not identical.
- Some sideloaded KFX books have no total, so only highlights sync for them.
- MOBI page numbers come from the `.apnx` page map (calibre's are estimates).
- macOS cannot open some files whose names were stored with decomposed
  accents on the Kindle's FAT volume; they are reported as warnings.

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT
