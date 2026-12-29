# Decomp README Generator

`cakeunbake report` writes the whole decomp README when the project has none, and otherwise rewrites only the block between `<!-- progress -->` and `<!-- /progress -->`. A golden test holds the format byte for byte.

## Layout

- An optional centered Ko-fi badge on line 1. The generator always writes it.
- Title `# <title> decompilation`, the matching decompilation line, and the no game content notice.
- An optional centered restoration block, written only when a link or image is configured.
- `## Progress` with the exact markers, an `all` row plus one row per version, each a [weighted score](#the-score), the optional website overview link when `map_link` is set, and one single column table per version holding its SHA256 and its code, data, functions and blobs rows. A binary without blobs reads `N/A` in its `blobs` row.
- `## License` and `## Dependencies` with the dependency markers.

## Configuration

These keys sit in the `[report]` table of `cakeunbake.toml`.

- `platform`, `docs_dir`, `map_version`, `map_link` and `map_repo` shape the intro and the overview image.
- `restoration_link`, `restoration_image` and `restoration_alt` turn on the restoration block.
- `dependencies` is a list of `[name, url]` pairs.
- `elf`, `map` and `skip_objects` make the report read the linked ELF and link map directly, see [N64 Build Passes](N64Build).

The overview image, the maps and the reports sit in `docs_dir`. It is `docs/Artifacts` unless the project file names another folder.

## The readme guard

`cakeunbake check` runs the readme guard on every decomp repository, the ones with a `cakeunbake.toml`. It reads `README.md` against the layout above and allows no extra top level section, so Status, Setup, Commands and Layout sections are findings. The generated README always passes. A repository with another README MUST be regenerated or brought to this format by hand. See [Handoff](Handoff) for the rules.

## The score

Every byte of an image sits in one of four disjoint buckets.

- **Code**: all executable bytes, dead and unreferenced leftover functions and PS2 VU microprograms among them.
- **Data**: read only and initialized data.
- **Blobs**: game assets inside the binary.
- **Container**: executable format and linker bytes. It weighs nothing.
  - N64: the ROM header and boot block, a gap of only `0x00` or only `0xFF` between claimed spans, and the trailing fill.
  - PS2: the ELF headers and tables, symbols, strings, `.mdebug`, `.reginfo`, fill, and every other byte outside code, data and decoded blobs.

Code, data and blobs each read 0 to 100% on their own, then weigh by one of two profiles.

| Binary | Code | Data | Blobs |
|---|---|---|---|
| With blobs | 80% | 12% | 8% |
| Without blobs | 80/92 (86.96%) | 12/92 (13.04%) | N/A |

The `all` row is the plain mean of the version scores. The first figure counts clean exact bytes, and the figure after `~` counts every byte that matches. A bucket of no bytes has nothing left to match and counts as whole. The arithmetic is exact and only the shown figure is floored.

`cakeunbake history` shows the same score. A snapshot of `progress.json` without `container` bytes is not scored, and the table names how many there are.
