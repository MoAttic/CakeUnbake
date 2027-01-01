# CakeUnbake Documentation

Vendor neutral reference documentation for CakeUnbake. Canonical Markdown and D2 diagrams live under `docs/` in git and mirror one way to GitHub Wiki on `main` pushes.

## Two-Track Timeline

Every game runs across two repositories that overlap naturally: the **Decomp** repository moves from a raw dump to `100%` byte-exact clean C, while the **Port** repository transitions from **Recomp** to an **Exact Native Port** as each gate unlocks.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="Artifacts/phases-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="Artifacts/phases-light.svg">
    <img src="Artifacts/phases-light.svg" alt="CakeUnbake Two-Track Decomp and Port Timeline">
  </picture>
</p>

## Pages

- [Getting Started](GettingStarted): Install the core with its plugins, then run `cakeunbake check` and `cakeunbake install-hooks`.
- [Plugins](Plugins): The console and language plugin contract, the standalone package layout and the `[project]` keys.
- [Phases](Phases): The one phase numbering, 0 through 6, with both Port Gates and the milestones up to Stable first light.
- [Milestone Gates](MilestoneGates): The exit gates to locate and seed the game random generator and to pace menus and gameplay from one module.
- [Port Parity](PortParity): The `cakeunbake parity` check that holds a port to the decomp and to the emulated original, and the case file of a port.
- [N64 Parity](N64Parity): The two witnesses of a cartridge, one that reads it by the data files of its decomp and one that runs it.
- [Shim Removal](Phase4ShimRemoval): Display timing and the stick mouse leave first. Then the gates of Phases 3 through 6 delete `shim/` and keep console saves.
- [Guardrails](Guardrails): Exact versus fuzzy grading with clean code rules folded in: a byte exact function with dirty source counts fuzzy, and which rules take a budget.
- [Inline Assembly](InlineAsm): Which assembly is no `cheat.inline-asm`: hardware instructions, hand-written routines and the `INCLUDE_ASM` scaffolding.
- [Handoff](Handoff): The three layer guardrail stack, what `cakeunbake check` runs, and the workflow for a contributor who takes over a decomp.
- [Meta](Meta): The one home of every documentation rule: folder, file names, generated pages, the Findings folder, the Home overview SVG link, wording limits, and the `wiki.no-meta-leak` gate.
- [Code Sourced Handbook](CodeSourcedHandbook): The inline `@behavior`, `@invariant`, `@bug`, `@hazard` and `@blob` docblock tags, the binary anatomy they generate (Header, Blobs, Artifacts, the mirrored Source tree and Findings), and the hard `cakeunbake check` gate.
- [Organic Headers](OrganicHeaders): The four zero rejiggle invariants that grow clean 1 to 1 headers and canonical structs without cascading edits across matched files.
- [Native UI and GFX](NativeUiGfx): The Phase 3 gates for menus, graphics, parity evidence and seeded replays, with links to the engine rules of MoTech.
- [Standalone Decomp](StandaloneDecomp): A decomp repository builds with only its compiler toolchain and has zero hard dependency on CakeUnbake, which only produces it, checks it and generates specs.
- [README Generator](ReadmeGenerator): The golden decomp README format, its optional restoration block and its `[report]` keys.
- [N64 Build Passes](N64Build): The `cakeunbake n64` subcommands, the linked ELF and link map report keys, the image name key and `blobs-decoded`.
- [MoDoc Style](MoDocStyle): Rule `style.modoc` for the CakeUnbake C docblock standard with `@param`, `@return` and `@note`, its budget, the strict touched function ratchet, and `cakeunbake spec` wiki page generation.
- [Vertical Phases Diagram](diagrams/phases.d2): D2 source showing Phases 0 through 6 and both Port Gates.
- [Shim Removal Diagram](diagrams/phase4-waves.d2): D2 source showing First light, Stable first light, Phases 3 through 6 and the permanent invariants.
