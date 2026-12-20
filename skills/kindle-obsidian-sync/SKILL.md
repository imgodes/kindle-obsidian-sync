---
name: kindle-obsidian-sync
description: Sync reading progress and highlights from a USB-connected Kindle into Obsidian book notes (Bookshelf plugin "Reading Journey" + a "Kindle Highlights" section). Use when the user says their Kindle is connected, asks to update/sync book notes, reading progress or Kindle highlights/clippings, or asks what was already synced from the Kindle. Works for sideloaded books that are not in Amazon's cloud.
---

# Kindle → Obsidian sync

The work is done by the `kindle-sync` CLI (this repository, installed by
`install.sh`). It reads the Kindle over USB, never writes to the device, and
edits notes additively: it only appends to sections and sets its own
`kindle-*` properties (plus `pages` when empty). It never deletes note content.

If `kindle-sync` is not on PATH, use `~/.local/bin/kindle-sync`, or run
`python3 -m kindle_sync` from the repository root.

## Memory of what was synced

Everything already synced is recorded in the state file
(`~/.local/state/kindle-obsidian-sync/state.json` by default): per book, the
note it maps to, last position/percent/date and the IDs of highlights already
written. Each highlight in a note also carries a block ID `^kh-<id>`. Because
of this, re-running is safe: unchanged books are left alone, and a highlight the
user deleted from a note is not re-added.

Always start by reading this memory:

```bash
kindle-sync status
```

## Workflow

1. **Check the device.** `ls /Volumes/Kindle/documents` (or the configured
   `kindle_root`). If missing, ask the user to connect the Kindle over USB and
   unlock it. Do not continue without it.
2. **Check config.** `~/.config/kindle-obsidian-sync/config.json` must have
   `vault` and `books_dir`. If missing, ask for the vault path and the book
   notes folder, then write the file (see `config.example.json`).
3. **Recall:** `kindle-sync status`.
4. **Preview:** `kindle-sync sync --dry-run`. Read it. Look for wrong matches
   (a book matched to the wrong note) and new notes that look like junk
   (dictionaries, test files). If something is off, fix config or the note's
   `kindle-title` property before writing.
5. **Write:** `kindle-sync sync`.
6. **Verify:** run `kindle-sync sync --dry-run` again: it must report
   `0 created, 0 updated`.
7. **Report** to the user, in their language: notes created, notes updated
   (with progress and number of new highlights), warnings (e.g. files whose
   names macOS cannot open), and books skipped for having no progress.

`kindle-sync sync` also fills empty `cover` (Kindle cover thumbnail copied into
the vault's `covers_dir`, Amazon URL, or Open Library) and empty `pages` from
online catalogs. `kindle-sync covers` does covers alone without the Kindle. To do only
that (no Kindle needed), run `kindle-sync pages --dry-run`, then
`kindle-sync pages`. Report the books still without pages so the user can fill
them by hand; never overwrite an existing `pages` value.

Use `kindle-sync scan` (JSON) when the user asks what is on the Kindle or how
far they are in a book without touching notes; add `--with-highlights` to get
the highlight text.

## What gets written

- Frontmatter: `kindle-progress` (percent), `kindle-page` (device page, MOBI
  and PDF only), `kindle-lastRead` (date); `pages` only if empty and the
  device knows the real page count. New notes also get `kindle-title`, which
  keeps the link to the book even if the note is renamed.
- `## Reading Journey` (Bookshelf format): `- YYYY-MM-DD: Started` when the
  journey is empty, `- YYYY-MM-DD: NN%` when progress moved past the last
  logged entry, `- YYYY-MM-DD: Finished` at ≥ 99 %. Manual entries are kept
  and respected (a lower device percent never adds a regressing entry).
- `## Kindle Highlights`: new highlights and notes from `My Clippings.txt`,
  skipping any text already present anywhere in the note.

## Caveats to mention when relevant

- Percent for KFX books is position ÷ end-of-book position, so it is close to
  but not exactly what the Kindle shows.
- Some sideloaded KFX books carry no total, so only highlights sync for them.
- Files with decomposed accents in their names can be unreadable from macOS;
  their highlights still sync via `My Clippings.txt`.
