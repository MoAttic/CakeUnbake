# N64 Parity

The `n64` plugin brings two witnesses for [Port Parity](PortParity). Both read `[shared]` of the case file, which says where the data files of a decomp name bytes and where a row holds what. Neither one runs a script of the decomp.

They share the color format of the console and the names of things. Their pixels, places and times come from different sources: the image for one, the memory of the running console for the other.

## Facts

- `lift.travel.N`, `lift.seconds.N`, `lift.rest.N`: how the platform with the instance number N moves.
- `lift.leaves.N`: from the emulator alone. It is `timed, timed`, for a platform that waits for a rider stops the run.
- `start.N`: from the archive alone. A place and a yaw without its sign.
- `texture.N`: the picture of a texture that an object of the level names.
- `light.N`: from the emulator alone. The mean color that the program gave the vertices of a scenery object.

## Shared settings

- `program` and `tables` name the inputs with the image and with the decomp.
- `[shared.space]`: `metres` of a unit, and `axes` with 1 or -1 for each axis.
- `[shared.level]`: `spans` is the table with the start and the end of each level, and `number` is the level. `movers` lists the objects that are platforms. `placed` and `scenery` describe the tables of the level, and `cells` leads to its grid.
- `[shared.objects]`: `spans`, and the ways to the `vertices` and the `batches` of a model.
- `[shared.pictures]`: `spans`, the bytes of the head with `format`, `width` and `height`, and the `bits` of each format. A texture with `sets` pictures shows the one named `picture`.
- `[shared.starts]`: `spans` and `number` of the table, its `stride` and the `scene` whose starts count.

A way is a list of member numbers through nested indexed sets.

## n64-archive

`[witness.source.lifts]` names a JSON `catalog` of the decomp, the way to the platforms of a level and the key of each value. `evidence` lists the data files whose digest the report holds.

## n64-emulator

- `core` names the input with the libretro core. `[options]` MUST choose a software renderer.
- `enter` and `load` are the buttons from power on to the menu and from the menu into the level. `START*6 60` holds START for 6 pictures and then nothing for 60.
- `[movers]`: `place_again` is how many bytes after its place a record repeats it. `watch` is how many pictures a platform is watched, at least one whole round.
- `[player]`: the copies of his place lie over the address `above`, at most `reach` units over his feet. `settle` is how many pictures pass after a move.

The witness moves the player next to what it measures, for a program may let far things sleep.
