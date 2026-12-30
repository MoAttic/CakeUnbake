# Clean Native UI and GFX

The gates of Phase 3 shim removal for a port that draws its own menus and game graphics. It binds N64 and PS2 ports alike. See [Phases](Phases) and [Shim Removal](Phase4ShimRemoval). MoTech owns how the engine draws, scales, seeds and captures, and each section links its page.

## 1. Parity means look and feel, not drawing quirks

Once a port reaches human player look and feel parity plus enhancements, the cartridge or console UI and GFX drawing quirks are not look and feel. Examples are display list ordering tricks, fixed function combiner workarounds and framebuffer or memory layout accidents. They do not need to be preserved.

Gameplay timing, logic quirks that players feel, and save formats keep their own rules and stay preserved as the Phase documents state.

## 2. Objective tests allow a clean refactor

Behavior objective unit tests with full branch coverage give the confidence to rip out legacy cruft. Pin what the code does for a player in tests first, then refactor the drawing code behind those tests until the legacy shape is gone.

## 3. Clean, objective, efficient drawing code

Draw both menus and game graphics with the CakeUnbake clean drawing pattern: small, objective and efficient code that reads straight through. Each draw path states its intent, takes its inputs as plain parameters, and carries no hidden console state. Document it with the docblock standard in [MoDoc Style](MoDocStyle).

## 4. Deterministic shader and pipeline prewarming

Startup builds every valid pipeline state of the base game and the loaded mods. Gate: no draw compiles a shader or builds a pipeline during play.

## 5. Dynamic UI scaling

Engine rules: [UI](https://github.com/MoAttic/MoTech/blob/main/docs/UI.md) and [Tenets](https://github.com/MoAttic/MoTech/blob/main/docs/Tenets.md). A port passes Phase 3 when all of these hold:

- No layout reads a console pixel table.
- Every menu fits and keeps its art unstretched at 9:32, 4:3, 16:9, 21:9 and 64:9, up to 8K.
- Menus wider than 16:9 stay centered on an obsidian black surround. Portrait menus stack, with 3D previews on top.
- A first boot centers the HUD on displays wider than 16:9 and uses the corners elsewhere. The pick is saved as an explicit setting.
- The safe zone slider runs from 0 to 15 percent and applies to every layout.
- Each transition takes the same time at 30 Hz and at 1000 Hz.

## 6. Side by side parity evidence

Side by side comparisons cover rendering graphics and GUI only. Every comparison pairs two builds under the same scenario.

- Left is the baseline: the reference build or the original console.
- Right is the native build with the same content and settings.

Both sides use the same [seed](https://github.com/MoAttic/MoTech/blob/main/docs/ParityAndPhases.md#deterministic-seeding), inputs, config and [save fixture](PortParity#seeded-save-fixtures), as far as the baseline allows. Note every setting the baseline cannot match.

- Stills: trigger each one on an exact simulation tick offset, never on a sleep. See [tick triggered stills](https://github.com/MoAttic/MoTech/blob/main/docs/ParityCapture.md#tick-triggered-stills).
- Boundary: capture code lives in the harness only. A release binary holds none. See the [harness only boundary](https://github.com/MoAttic/MoTech/blob/main/docs/ParityCapture.md#harness-only-boundary).
- Saves: load one seeded Controller Pak or PS2 Memory Card fixture on both sides, separate from the host config.
- Sweeps: capture every weapon and asset in high and low detail.
- Capture: record both sides the same way, fullscreen and at matching video quality. Never record the native side in a floating window.
- Menus: capture every menu and submenu, in every combination of choices that changes what is shown. Walk all combinations in one continuous session and never restart from scratch between menus.
- Photos: individual PNG files, shown in a grid of two columns with each pair on one row.
- Clips: quick demo clips of the seeded scenarios, H.264 video with AAC audio in MP4, written faststart. Check each file with `ffprobe`.
- Never build contact sheets.

A reader judges what is drawn: scene rendering, HUD, menus, text, layout and art. A difference is either a defect to fix or an intended change that is written down with its reason. Sound, controls and timing are checked outside these pairs.

Gate: every menu combination and every quick gameplay demo clip has a pair, baseline on the left and native on the right. Each visible difference is fixed or is a listed enhancement.

The pairs are for the eye. [Port Parity](PortParity) checks the decoded textures and the measured behavior by number. Engine rules: [Parity Capture](https://github.com/MoAttic/MoTech/blob/main/docs/ParityCapture.md).

## 7. Deterministic RNG seeding

Engine rule: [Deterministic seeding](https://github.com/MoAttic/MoTech/blob/main/docs/ParityAndPhases.md#deterministic-seeding). The seam lands before Stable first light. Gates:

- With a pinned seed and the same inputs, a scenario repeats every simulation draw at any display rate.
- Each draw site keeps the odds and ranges of the original.
- The original console generator remains only in a replay importer.

## 8. Behavior parity gives refactor confidence

The goal is full parity of everything a player can see, hear or feel. With that pinned, a port can refactor away from N64 and PS2 quirks and keep the authentic look and feel. Three layers enforce it together.

- **Engine mechanisms:** The seeded RNG seam, the fixed tick clock and demo replay make a run repeatable.
- **Conformance tests:** The tests in section 2 pin each player visible behavior and must pass before and after a refactor.
- **Phase gates:** The exit gates in [Phases](Phases), such as matching golden frames for graphics, prove the result. The side by side evidence in section 6 proves graphics and GUI. A difference a player can notice fails parity unless it is a listed enhancement.
- **Engine port gates:** The port passes MoTech [conformance](https://github.com/MoAttic/MoTech/blob/main/docs/GameModConformance.md) and the [size and rate matrix](https://github.com/MoAttic/MoTech/blob/main/docs/ParityCapture.md#size-and-rate-matrix). A PS2 port also meets the [field pacing budgets](#9-ps2-field-pacing-budgets).

## 9. PS2 field pacing budgets

A PS2 game steps on display fields. Use the exact rate: 60000 ticks in 1001 seconds for 59.94 Hz video and 50 ticks a second for 50 Hz video.

- The field period is 16.68 ms at 59.94 Hz and 20.00 ms at 50 Hz.
- The p99 of the field interval is at most 1.2 periods. That is 20.02 ms at 59.94 Hz and 24.00 ms at 50 Hz.
- The p99 of the GPU time is under 4 ms at both rates.
- No catch up burst happens at either rate.

- Measure over 1800 consecutive fields, with the frame times taken from the harness.
- A burst is two or more fields stepped before one present. One burst fails the run.
- The sum of guest work, drawing and present on one thread MUST fit in one field. Move drawing to the GPU and off the simulation thread when it does not.
- A pacing fix MUST keep the replay exact: the same seed and inputs give the same state on every tick.

Pacing is the one place where the harness reads a clock. It measures time there and never triggers a still.
