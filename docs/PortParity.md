# Port Parity

`cakeunbake parity` checks what a port does and ships against the decomp and against the original program in an emulator. It replaces reading two versions side by side by hand.

```sh
cakeunbake parity
cakeunbake parity <case> --input <name>=<path> --out <empty folder>
```

The first form lists the installed cases. The second one exits 0 only when every fact matches.

## Three witnesses

A case names facts, such as the travel of a lift in metres or the pixels of one texture. Three witnesses answer them:

- `source` reads the decomp: its code, its tables and its decoders.
- `reference` runs the original program in an emulator and measures it.
- `port` reads what the port ships, or runs the code of the port.

The first witness in this order that answers a fact is what the others are held to.

- Witnesses MUST NOT share a decoder. Two readings by one reader agree on its mistakes.
- The reference MUST measure. A fact copied from the decomp under its name proves nothing.
- A witness that cannot answer MUST raise `ParityError`.

## Rules

Each fact falls under exactly one `Rule` by the start of its name. A rule holds the unit, the tolerance and the witnesses that have to answer. The tolerance covers what the measurement cannot see, such as half a tick, and never a known defect.

A rule MAY let one witness off. It then needs a `waiver` in words, and the report prints it.

## What fails

- `mismatch`: two witnesses differ by more than the tolerance.
- `missing`: a witness did not answer a fact its rule asks of it.
- `waived`: a witness answered a fact its rule lets it off, so the waiver is out of date.
- `unruled`: a fact falls under no rule or under two.
- `idle`: a rule has no facts.

A case where no rule asks one of the three witnesses is refused, and so are an unknown input, a number that is not finite and a witness with no evidence.

## The report

`--out` gets `parity.json` with the schema `cakeunbake.parity/1`, `parity.txt` for a reader, and a PNG of each witness for every picture that fails. The same evidence gives the same bytes. The report names inputs by digest or version and holds no path and no time. The pictures are game content, so they MUST stay untracked.

## Add a case

A case lives in the port repository, since it knows the game. Extend `ParityCase` from `cakeunbake.parity.contract`, set `name`, `title`, `inputs` and `rules`, and implement `testify(role, inputs)`. Register the instance under the entry point group `cakeunbake.parity` by its own name.

## The emulator

`cakeunbake.parity.libretro` steps any libretro core with no window, sound or clock. A `Machine` takes the core, the program and the core options.

- `run(pictures, buttons, stick)` steps an exact number of pictures with fixed input.
- `memory()` is the live system memory in the byte order of the core.
- `picture()` is the last picture as RGBA8.
- `save()` and `restore()` hold the state of the console.

The options MUST choose a software renderer. A core that asks for a graphics context is refused, and so is an option that the core does not know.

[Parity Capture](https://github.com/MoAttic/MoTech/blob/main/docs/ParityCapture.md) holds the rules for ticks, seeds and saves.
