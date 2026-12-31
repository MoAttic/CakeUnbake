# Decomp README Generator

`cakeunbake report` writes the whole decomp README when the project has none, and otherwise rewrites only the block between `<!-- progress -->` and `<!-- /progress -->`. A golden test holds the format byte for byte.

## Layout

- Title `# <title> decompilation` on line 1, the matching decompilation line, and the no game content notice.
- One centered block with the restoration link or image, only when one is configured.
- No Ko-fi badge or link, and no support art or support page link.
- `## Progress` with the exact markers, an `all` row plus one row per version, each a [weighted score](#the-score), the optional website overview link when `map_link` is set, and one single column table per version holding its SHA256 and its code, data, functions, blobs and [linking](#the-linking-row) rows. A binary without blobs has no `blobs` row.
- `## License` and `## Dependencies` with the dependency markers.

## Configuration

These keys sit in the `[report]` table of `cakeunbake.toml`.

- `platform`, `docs_dir`, `map_version`, `map_link` and `map_repo` shape the intro and the overview image.
- `restoration_link`, `restoration_image` and `restoration_alt` add the restoration link or image in the centered block.
- `dependencies` is a list of `[name, url]` pairs.
- `elf`, `map` and `skip_objects` make the report read the linked ELF and link map directly, see [N64 Build Passes](N64Build).

The overview image, the maps and the reports sit in `docs_dir`. It is `docs/Artifacts` unless the project file names another folder.

`cakeunbake report` is the one writer of the objdiff `report-<version>.json`. A decomp uploads its reports with one CI job that MUST call the shared workflow at a pinned commit. It waits for no other job, since the reports are tracked files:

```yaml
report:
  if: github.server_url == 'https://github.com'
  uses: MoAttic/CakeUnbake/.github/workflows/report.yml@<commit>
```

A push to main then uploads one artifact per version, `<version>_report`, holding `report.json`. A version without a tracked report stops the job.

## The readme guard

`cakeunbake check` runs the readme guard on every decomp repository, the ones with a `cakeunbake.toml`. It reads `README.md` against the layout above and allows no extra top level section, so Status, Setup, Commands and Layout sections are findings. The generated README always passes. A repository with another README MUST be regenerated or brought to this format by hand. See [Handoff](Handoff) for the rules.

## The score

Every byte of an image sits in one of four disjoint buckets.

- **Code**: all executable bytes, dead and unreferenced leftover functions and PS2 VU microprograms among them.
- **Data**: read only and initialized data.
- **Blobs**: game assets inside the binary.
- **Container**: container and linker overhead, which is executable format bytes and [alignment padding](#the-linking-row). It weighs nothing.
  - N64: the ROM header and boot block, a gap of only `0x00` or only `0xFF` between claimed spans, and the trailing fill. The last run of the image counts at any length. A run right before it counts from 4,096 bytes on.
  - PS2: the ELF headers and tables, symbols, strings, `.mdebug`, `.reginfo`, fill, and every other byte outside code, data and decoded blobs.

Code, data and blobs each read 0 to 100% on their own, then weigh by one of two profiles.

| Binary | Code | Data | Blobs |
|---|---|---|---|
| With blobs | 80% | 12% | 8% |
| Without blobs | 80/92 (86.96%) | 12/92 (13.04%) | 0 |

The `all` row is the plain mean of the version scores. The first figure counts clean exact bytes, and the figure after `~` counts every byte that matches. A bucket of no bytes is no progress: it weighs nothing, the other buckets share its weight in the ratio of theirs, and its own row and report percentages read 0.00%. A version with no bytes in any bucket scores 0.00%. The arithmetic is exact and only the shown figure is floored.

`cakeunbake history` shows the same score. A snapshot of `progress.json` without `container` bytes is not scored, and the table names how many there are.

A project that [tracks its whole disc](Plugins#whole-disc) counts the disc as its image.

## The linking row

The `linking` row shows the container bytes out of the container bytes. Every one of its bytes is accounted for, so its bar is always full at 100.00%, also at `0 of 0`, and the row has no matched share. The `container` block of `progress.json` splits its `total`.

- `image`: the bytes outside every code and data region, which are the headers, the tables and the fill between regions.
- `alignment`: fill of only `0x00` or only `0xFF` inside a code or data region, counted as `code` and `data`.
- `slack`: other bytes the original linker left between two objects, counted as `code` and `data`.

A hole in a code or data region leaves the `total` of that bucket only when every proof holds.

- No function, exact data, symbol, data unit or label claims a byte of it. The two labels GCC writes for each file claim none.
- It is shorter than the alignment its end sits on, 16 bytes at most.
- Each end touches a matched function, exact data, an object section of the link map or the end of the region.
- It is not the delay slot of a jump or branch.
- Bytes that are not uniform fill count only with a link map that shows them between two object sections.

A hole that fails one proof stays in code or data and keeps that row below 100%. A compressed segment holds no image bytes of its own, so its padding stays too. A tree with its own report calls `region_padding` and `container_bucket` of `cakeunbake.phase1.padding`.
