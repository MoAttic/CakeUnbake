# PlayStation 2 console plugin

The `ps2` console: an EE program, the R5900 EABI and the Sony SDK.

- Reads a disc image or a lone program and hashes with SHA-256 the program the build recreates.
- Loads every program of a disc: EE programs, IOP modules (IRX) and the modules inside an IOP image.
- Target flags for the `ee-gcc` and `gcc` compiler families.
- Knows the SCE, newlib and GCC runtime libraries.
- Adds `cakeunbake ps2-blobs`, which decodes the blob bytes of each program ELF into `build/<v>/blobs-decoded.json`.
- Pairs with the [C](../../languages/c/README.md), [C++](../../languages/cpp/README.md) and [assembly](../../languages/asm/README.md) plugins.

See the [plugin contract](../../../docs/Plugins.md).
