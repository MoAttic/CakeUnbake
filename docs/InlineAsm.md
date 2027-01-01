# Inline assembly

Part of [Guardrails](Guardrails.md).

## Assembler macros outside a body

An assembler macro named for an instruction rewrites that instruction in the compiler output below it. The function reads as plain C, but its bytes come from the macro, so it counts fuzzy.

- The macro reaches the next function when it purges itself or when a condition inside it ends it.
- Any other macro reaches every function up to a file scope `.purgem` of its name, or up to the end of the file.
- A helper macro that puts such a macro in place counts the same way, up to the `.purgem` of the helper.
- The text is read through the C macros of the file and of the headers it includes, `#op` strings too.
- A macro in an included header starts at the `#include` line.
- A macro inside `#if` counts for every version, as inline assembly in a body does.
- A macro with any other name, such as `glabel`, changes no compiled function and is not counted here.

## Hardware instructions

- `[guard] hardware_asm` lists the instructions that no compiler emits from C, such as `sync`, `sync.l` and `sync.p`.
- A macro whose whole body is one `__asm__` statement of one listed instruction is no `cheat.inline-asm`, where it is defined or used.
- The instruction MAY take operands, such as `mfc0 %0,$12` with `"=r"(status)`. Each operand is a parameter of the macro with one plain constraint, and the instruction MUST name every one of them.
- A clobber, an operand that is read and written, a line break, a separator and a second instruction all stay a cheat.
- All other inline assembly stays a cheat, and so does a listed instruction written outside such a macro, outside a listed hand-written routine.

## Hand-written routines

- `[guard] hand_written` lists routines that are hand-written assembly in the original, each as `path:function`.
- The body of each MUST hold a comment that starts `Hand-written assembly:` and says why.
- Inside a listed body, inline assembly is no `cheat.inline-asm`. Every other rule still judges it.
- An entry that names no file, no function or a body without that comment stops every guard.

## INCLUDE_ASM scaffolding

- In a file named `include_asm.h`, the definitions of `INCLUDE_ASM`, `INCLUDE_RODATA`, `INCLUDE_DATA` and `INCLUDE_BSS` are no `cheat.inline-asm`.
- Each MUST be one `__asm__` statement without operands that only switches section, sets `at` or `reorder`, includes the symbol's `.s` file, reserves space or purges the label macros.
- An instruction or any other directive stays a cheat, and so does all other inline assembly in that file.
- A use of `INCLUDE_BSS` stays a `cheat.inline-asm`.
