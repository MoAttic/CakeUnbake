# Nintendo 64 console plugin

The `n64` console: a cartridge ROM, the VR4300 o32 ABI and the libultra SDK.

- Reads z64, v64 and n64 word orders and hashes z64 bytes with SHA-1.
- Target flags for the `ido` and `gcc` compiler families.
- Unpacks segments held in RNC blocks.
- Decodes and encodes VADPCM audio in `cakeunbake_n64.vadpcm` and `cakeunbake_n64.vadpcm_kit`.
- Adds the `cakeunbake n64` [build passes](../../../docs/N64Build.md).
- Brings the witnesses `n64-archive` and `n64-emulator` for [port parity](../../../docs/N64Parity.md).
- Pairs with the [C](../../languages/c/README.md), [C++](../../languages/cpp/README.md) and [assembly](../../languages/asm/README.md) plugins.

See the [plugin contract](../../../docs/Plugins.md).
