# Plugins

The core ships no console and no language. Each one is a package of its own under `plugins/`. Every console pairs with every language.

## Layout

```
plugins/
  consoles/<name>/    pyproject.toml, README.md, src/cakeunbake_<name>/, tests/
  languages/<name>/   pyproject.toml, README.md, src/cakeunbake_<name>/, tests/
```

A console plugin MUST register its instance under the entry point group `cakeunbake.consoles`. A language plugin MUST register under `cakeunbake.languages`. The entry point name MUST equal the plugin name.

## Console plugins

A console extends `ConsolePlugin` from `cakeunbake.plugin`.

- Data: `name`, `title`, `hash_algorithm`, `report_kind`, `abi`, `families`, `asflags` and `libraries`.
- `unpack`, `header`, `readers` and `image_name` read a dump and name the image.
- `target_compile_flags` and `target_assemble_flags` give the flags of the console. An unknown compiler family is refused.
- `supports_language` answers true unless the console overrides it.
- `register_cli` MAY add subcommands, as the [N64 build passes](N64Build) do.

## Whole disc

A project with a `[disc]` table tracks every byte of a raw CD disc of 2352 byte sectors. Code, data, blobs and container MUST add up to the disc. A missing or a doubled byte stops the report.

```toml
[[version]]
name = "us"
dump = "roms/us/PROGRAM"
disc = "roms/us/disc.bin"
disc_hash = "<sha256 of the raw disc>"
program = "PROGRAM"

[disc]
media = "cd"
filler = ["ZDATA1."]
blob_kinds = ["music"]
```

`disc` MAY be a CHD, a BIN or an ISO. All three keys of `[disc]` are required.

| Bytes | Bucket | Who names them |
|---|---|---|
| Sync, address, subheader and check codes | container `framing` | core |
| System area, descriptors, path tables, folders, `SYSTEM.CNF` | container `volume` | core |
| Slack, gaps and tail of one repeated byte | container `fill` | core |
| Slack, gaps and tail of other bytes | blobs `other` | core |
| Sections of every program | code and data | console |
| The rest of a program file | container `programs` | console |
| The format of a pack | container `archives` | tree |
| A member of a pack | blobs of its kind | tree |
| A filler file | container `filler` | project |
| Any other file | blobs `other` | nobody, so no credit |

- A console that reads discs implements `programs`: every program of the disc, the boot program first. Each one names its `source` file, its `offset` in the file and its `processor`. The other programs count as unmatched.
- A filler claim holds only when the file repeats one unit of at most 16 bytes and no program names it. A name that matches no file is refused.
- The weights stay 80, 12 and 8. Container weighs nothing.

- A console that reads discs implements `function_count`, the functions of a program after the boot program. They count as unmatched in the functions total.
- `cakeunbake report` writes `versions/<v>/modules.tsv` with those counts from the disc. A machine without the disc reads the tracked file, which MUST name exactly those programs.

### Files of the tree

`build/<v>/disc-splits.json` maps a file to parts that tile it. A kind is `archive` or one of `blob_kinds`.

```json
{"DATA.PAK": [{"start": 0, "size": 12, "kind": "archive"}, {"start": 12, "size": 100, "kind": "music"}]}
```

`build/<v>/blobs-decoded.json` lists decoded spans by file. The `fields` tile the span. A field named `rest` holds bytes the decoder carries along unread, and they earn nothing. An exact entry also holds `encoded_sha256`, the hash of what the encoder writes, which MUST equal the hash of those bytes of the disc.

```json
[{"path": "DATA.PAK", "start": 12, "size": 100, "exact": false, "fields": [{"name": "samples", "start": 12, "size": 100}]}]
```

### disc.tsv

`cakeunbake report` writes `versions/<v>/disc.tsv` after the sum equals the disc. The tree tracks it. It holds no game bytes. A machine without the disc reads it, adds it up again and checks `disc_hash`.

The cart gains `disc`, `programs`, `blobs.kinds` and `container.kinds`. `rom_size` and `sha256` are those of the disc. The readme guard checks that the kinds and the programs add up.

## Language plugins

A language extends `LanguagePlugin` from `cakeunbake.language`. It holds `name`, `title`, `suffixes`, `headers`, `dialect` and `argv(console, toolchain, source, output, includes)`.

`dialect` MUST be `c`, `c++`, `asm` or `other`. The core keeps no suffix list, so the guardrails, the unit map and the dig ask the installed languages which files are source and which belong to the C family.

- `c` owns `.c` and `.h`. It needs `[toolchain] cc`.
- `cpp` owns `.cpp`, `.cc`, `.cxx`, `.hpp`, `.hh` and `.hxx`. It needs `[toolchain] cxx`.
- `asm` owns `.s`, `.S`, `.asm`, `.inc`, `.dsm`, `.vsm` and `.vcl`. It needs `[toolchain] as`.

Two languages MUST NOT claim one suffix.

## Project file

`[project] console` MUST name an installed console. `[project] languages` MAY list the languages of the tree. Every listed language MUST be installed.

```toml
[project]
console = "ps2"
languages = ["c", "cpp", "asm"]
```

`cakeunbake plugins` prints every installed console against every installed language.
