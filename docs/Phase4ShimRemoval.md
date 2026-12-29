# Shim Removal Gates: Phases 3 Through 6

This page holds the console agnostic gates for deleting every hardware shim. Deletion starts at **Port Gate 2** (byte exact proof with zero cheats, the port running on recreated source). It ends when `shim/` no longer exists. Each phase closes only after the earlier one passes. The phase numbers are those of [Phases](Phases), and no repository keeps its own.

MoTech owns how the engine works. Each phase below names its gate and links the engine rule.

## Ledger and Gate Rule

Track every remaining console API symbol in a monotonic deprecation ledger. The open count may only fall, and marking a symbol removed bans it across game source. A phase closes when three things hold:

- Its symbols read zero in the ledger.
- Its replay and determinism harnesses stay green.
- Its removed shims are deleted from the tree, not bypassed.

## Permanent Invariants (Never Removed)

These are preservation features, not shims, and they survive Phase 6:

- **Console save interoperability:** Authentic save and memory card images (N64 Controller Pak, PS2 Memory Card, GameCube `.gci` and `.raw`) stay readable and writable. Saves move between real hardware, flashcarts, emulators and the native port. Host only preferences live in a separate host config.
- **Installer, crash reporter and uninstaller:** The [setup kit](https://github.com/MoAttic/Shimmy/blob/main/docs/Architecture.md) owns them, apart from console behavior.
- **Regression, determinism and replay harnesses:** Golden frame, audio, input and demo playback tests stay forever to catch drift in every phase.

## Before Phase 3: Timing and Mouse

Two changes do not wait for Port Gate 2. They close at Stable first light, on recompiled or recreated code alike, because display timing and a stick emulated mouse cause jitter.

- **Display timing off gate:** No VI or VBlank interrupt starts a tick, a picture or an audio refill. A replay yields identical state at two different display rates.
- **Native mouse look gate:** Mouse counts reach the view through `motech_look`, and `motech_mouse_to_stick` is not linked.
- The interrupt and controller shims MAY stay for code that still calls them, until Phases 4 and 5 delete them. They drive nothing.
- Engine rule: [Display timing and mouse look](https://github.com/MoAttic/MoTech/blob/main/docs/ParityAndPhases.md#display-timing-and-mouse-look).

## Phase 3: Delete Graphics Shims

Phase 3 proves the decomp byte exact, then deletes the console graphics shims.

- Cut over pass by pass so regressions stay isolated: HUD and menus, then particles and effects, then world and actors.
- Textures, models and tables load from open, editable packs, never from raw console formats at draw time.
- Each scene decoder can stop and restart on any frame.
- No draw compiles a shader or builds a pipeline during play.
- Engine rules: [UI](https://github.com/MoAttic/MoTech/blob/main/docs/UI.md) and [Packs](https://github.com/MoAttic/MoTech/blob/main/docs/Architecture.md#packs-and-content-sandboxing). Drawing gates: [Native UI and GFX](NativeUiGfx).
- Exit gate: zero graphics shim symbols in the ledger, zero display list or register stream calls in game source, and golden frames match.

## Phase 4: Delete the Guest OS and Audio Microcode

- Delete guest threads, message queues, interrupt driven task switching, vendored audio microcode and the virtual clock FIFO.
- Engine rule: [Loop](https://github.com/MoAttic/MoTech/blob/main/docs/Architecture.md#console-config-and-loop).
- Exit gate: zero display interrupt, guest thread and audio microcode symbols in the ledger, and a replay yields identical state at any display rate.

## Phase 5: Move Assets, Storage and Controllers Off the Bus

- Replace cartridge or disc DMA, card controller calls, controller polling packets and pad RPC wrappers.
- No raw image offset and no runtime byte swap remains.
- Engine rules: [Packs](https://github.com/MoAttic/MoTech/blob/main/docs/Architecture.md#packs-and-content-sandboxing) and [Controllers](https://github.com/MoAttic/MoTech/blob/main/docs/Architecture.md#second-rule-one-controller-contract).
- Exit gate: zero bus, DMA, card controller and controller packet symbols in the ledger, and saves still round trip with real hardware images.

## Phase 6: Pure Native Engine

- Delete `shim/` completely, along with guest memory windows, address translation, placeholder reservations and fault handler shims.
- The build has no console SDK header, no guest address type and no shim include path.
- Exit gate: the ledger is empty, `shim/` is gone, and only the permanent invariants remain.

## Mapping Phases to Roadmaps

- **Phases 0 and 1 to Port Gate 1:** Recompilation and installers.
- **Port Gate 1 to Stable first light:** Display timing off, native mouse look, widescreen and steady frame times.
- **Phases 2 and 3 to Port Gate 2:** The 1.0 native port, byte exact across regional releases.
- **Phases 3 through 6:** Shim removal, then rollback netcode, browser builds and sandboxed modding, with console saves kept.
