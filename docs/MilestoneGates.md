# Milestone Gates

This page is normative. The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

These are the exit gates from the random generator of a decomp to the [clean code milestones](Phases#clean-code-milestones) of its port. A milestone is not a phase and carries no number.

## Locate the generator

This gate is part of Phase 2 in the decomp. `cakeunbake.toml` MUST name the game random generator:

```toml
[rng]
draws = ["RandomNext"]
state = ["gRandomState"]
```

- `draws` MUST list every function that draws from the generator.
- `state` MUST list every data symbol that keeps its state.
- Both keys are required, each with one or more names, and no other key is read.
- Each name MUST be a function or data symbol, as its key says, in the symbol table of every version.
- `cakeunbake phase` MUST hold Phase 2 open until every name is found. Phase 2 open keeps the Exact Native Port gate shut.

## Seed the generator

Exit gate of the seedable random seam in a port:

- One module MUST own every `draws` function and `state` symbol, and no other file uses them.
- That module MUST set the whole state from one seed.
- A test MUST rerun one problem spot twice from one seed and get the same draws.

Behavior gates: [deterministic RNG seeding](NativeUiGfx#7-deterministic-rng-seeding).

## One timing module

Exit gate of the Quake 3 style framerate unlock in a port:

- One module MUST own every wait, frame cap and swap interval.
- Menus and gameplay MUST both take their pace from it. No other file waits or sets a swap interval.
- A fake clock test MUST drive a menu loop and the gameplay loop through it, capped and unlocked.
- The test MUST find the same simulation tick count at every display rate.

Display rules: [shim removal timing](Phase4ShimRemoval#before-phase-3-timing-and-mouse).

## Who checks

`cakeunbake` checks decomps, so it checks the first gate only. A port proves the other two by its own tests. A static check of a port belongs in `motech_guard`.
