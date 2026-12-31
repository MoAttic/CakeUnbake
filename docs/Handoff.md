# Handoff

This page is normative. The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

## The three layers

A contributor who takes over a decomp meets three layers. Each layer runs the same rules.

1. The local hook MUST be installed with `cakeunbake install-hooks`. It writes `.git/hooks/pre-push` and runs `cakeunbake check` before each push.
2. The CI gate MUST run `bin/test`, `bin/lint` and `bin/hygiene` on every pull request and push. It MUST check every commit message.
3. The phase gates MUST hold. `cakeunbake phase` reads five phases from the files. A later phase MUST NOT be done while an earlier phase is open.

A rule MUST NOT have a switch. A bypass of one layer is caught by the next.

## The check command

`cakeunbake check` MUST run every guard of a decomp. It MUST refuse a tree with no `cakeunbake.toml`. `motech_guard` checks games and libraries.

- A decomp runs hygiene, lint, the phase structure rules, the readme rules, the wiki rules and the spec rules.
- `cakeunbake plugins` prints the Console by Language matrix of the console and language plugins.

The exit code MUST be 1 when any guard that ran has a finding.

`cakeunbake wiki-mirror DOCS WIKI` writes the docs into a GitHub Wiki checkout under flat page names.

## Hygiene rules

- A tree MUST NOT track a ROM, a disc image, a disc file, a game binary or any binary file. A PNG under `docs/` passes.
- A tree MUST NOT track a file over 2 MiB or a file in `asm/`, `roms/`, `build/`, `assets/`, `toolchain/`, `extracted/` or `.cakeunbake/`.
- A tree MUST NOT track assembly generated from a dump, a long run of data lines or hex words that spell game data.
- A source file MUST NOT only include the dump assembly of a unit that is data in every version.
- A tree MUST NOT track a private host name, a private address or an absolute host path.
- A commit MUST be one `type(scope): subject` line. It MUST NOT carry an AI trailer.
- A `commit-msg` hook SHOULD run `cakeunbake commit-msg`, which also refuses a second sentence and a second author.
- `cakeunbake hygiene` runs the file rules alone. It reads no commit and needs no dump and no build.
- A tracked text file and a commit message MUST NOT write an internal ruling number. Rule `hygiene.internal-ruling` has no waiver.

## Code rules

- Code MUST NOT hold inline assembly, a pointer offset cast, byte array indexing, a raw hex address cast or void pointer arithmetic.
- A name MUST NOT be a Ghidra or m2c machine name. That covers `uVar1`, `local_20`, `param_1`, `FUN_` and `DAT_`.
- A C, C++ or header file MUST hold at least two lines of code. A header that defines a function like macro passes.
- A cheat MUST NOT have a budget above zero in `[guard.budget]`.

## Structure rules

- The repository root MUST NOT hold a source file.
- Recipes MUST live under `recipes/`. The `versions/` folder MUST hold one folder per version.
- A folder MUST NOT be named for a phase.
- A claim `[guard] phase = N` MUST fail while an earlier phase is open.

## Readme rules

A decomp repository MUST hold the one canonical `README.md` that [ReadmeGenerator](ReadmeGenerator) writes.
The readme guard reads the text and names the rule, as `readme.title` or `readme.sections`.

- Line 1 MUST be the H1. It MUST end in `decompilation`, and the intro line MUST name the same title.
- The no game content notice MUST follow the intro. One centered block MAY follow it, with the restoration card.
- The file MUST NOT hold a Ko-fi badge or link, support art or an `itsmo.me/support` link.
- The H2 sections MUST be Progress, License and Dependencies, in that order.
- The file MUST NOT hold any other H2 section such as Status, Setup, Commands or Layout, and MUST NOT hold an H3.
- Progress MUST hold the progress markers, an `all` row, one row per version, and one single column table per version.
- Each table MUST hold the SHA256 and the code, data, functions, blobs and linking rows, without the blobs row for a binary without blobs.
- The `all` and version rows MUST be the [weighted score](ReadmeGenerator#the-score).
- License MUST link the CC0 1.0 `LICENSE`, and Dependencies MUST hold the dependency markers.

## Wiki rules

The wiki guard reads the repository with the rules of [Meta](Meta). A finding names the rule and the line.
A contributor MUST fix the finding and MUST NOT lower a rule to pass.

A contributor MAY record a notable reverse engineering discovery or a recurring engine defect in the Findings folder.
It is written by hand in a mechanical tone, and `cakeunbake spec` adds its navbar and its Related footer.
The rules for the folder live in [Meta](Meta).

## The handoff workflow

1. Clone the repository and run `bin/dev-setup`.
2. Run `cakeunbake install-hooks`.
3. Run `cakeunbake check` and `cakeunbake phase`. Read what is open before touching code.
4. Work on a branch. Run `bin/test`, `bin/lint` and `bin/hygiene` before each push.
5. Commit with one line and no trailer.
6. Fix a finding in the code. A contributor MUST NOT lower a rule to pass.
7. A wrong rule SHOULD be changed in this framework, in its own commit, with a test.
