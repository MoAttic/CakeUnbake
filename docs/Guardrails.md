# Guardrails

This page is normative. The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

## Exact and fuzzy grading

Grading has no extra progress bar. A function is exact only when its bytes match and its source is clean. The same detectors that `cakeunbake lint` runs also judge each function in `cakeunbake report` and `cakeunbake phase`, so both count the same exact functions.

- A function that the build calls exact MUST count fuzzy while its body is not clean source.
- A function that the build calls exact MUST count fuzzy while a repo struct it names is not clean source.
- A demoted function MUST keep its fuzzy score, so a byte exact dirty function reads about 100 percent fuzzy.
- Cleaning the source MUST restore the exact count with no other change.

## What makes a function dirty

- A cheat: `cheat.*` rules such as inline assembly, `FAKEMATCH`, raw pointer offsets and byte indexing.
- A variable pinned to a register, such as `register int x asm("$3")`, in any spelling of the keyword. It counts as `cheat.inline-asm`.
- A use of a macro that expands to inline assembly, by itself or through another macro, in the file or in a header it includes. It counts as `cheat.inline-asm` in the function that uses it.
- An assembler macro outside every body, such as `__asm__(".macro sw reg,slot ...")` at file scope, that takes the name of an instruction. It counts as `cheat.inline-asm` in each function it reaches. See [Assembler macros outside a body](InlineAsm.md#assembler-macros-outside-a-body).
- A cheat in an `inline` helper of the same file. The compiler puts the helper inside each function that calls it, so each of those is dirty too.
- A machine name such as `uVar1`, `local_20` or `param_1`, and a decompiler temporary such as `temp_*` or `var_*`.
- A `.pad` or `.gap` access, and an inline struct with a `pad`, `gap` or `unk` array.
- A View type: rule `structure.view-struct`.
- A header struct that hides a pad: rule `structure.header-pad-struct`. See [Header pads](#header-pads).
- A generic numbered field such as `value0`, `field_0x10` or `unk4`, and a raw scalar `__builtin_memcpy` type pun: rule `naming.placeholder-field`.

## Header pads

A pad is a field not found yet, whatever name it takes. The rule `structure.header-pad-struct` reads each field of a header struct outside `lib/`.

- An array or scalar MUST NOT be named `pad`, `padding`, `gap`, `unk`, `unknown`, `unused`, `unread`, `reserved`, `dummy`, `spacer` or `filler`. Letter case, a prefix such as `m_`, an offset (`unused_1C`) and a storage word (`reservedWord`) change nothing.
- A place beside another field (`padBeforeValue`, `gapAfterMode`) names no field, for an array and a scalar alike.
- An array MUST NOT end in a pad word (`slotPadding`) or take a `sizeof` arithmetic size.
- A name that says what the field holds is no pad by name: `reservedCount`, `unreadMessages`, `padIndex`. So is a struct or a typed pointer named `pad`, `gap`, `dummy`, `spacer` or `filler`, such as a controller pad.
- A byte array that no code reads, and a scalar number or `void *` whose first word is a pad word (`padValue`, `reservedState`), MUST list the functions that touch its bytes, such as a whole struct copy. Write `@readers Player_Save, Player_Load` in the comment on its line or right above it.
- Each listed reader MUST be a function of the tree, and its body MUST name the field or its struct.
- The reader check starts when no unit is unmapped and no `INCLUDE_ASM` is left, since a reader may be assembly until then. It skips a union, a struct no code uses and a struct whose values the source writes out.
- `@readers` MUST NOT excuse a pad name. Rename the field.

### Unread ranges

A range of bytes that no code reaches holds no field to find. Name it `unread` and its offset in hexadecimal capitals, and write `@unread` in the comment on its line or right above it:

```c
/** @unread No code of any edition reaches these bytes. */
u8 unread634[4];
```

It is then no finding and demotes no function, but only while the C source of the whole tree proves it. A refused range stays a finding, and the finding says why. The proof reads no dump, so CI and a checkout with dumps give the same count and share one budget.

- **Name:** an unread range MUST take this one name. A bitfield that starts inside a byte adds its first bit, as in `unread8_3`. A field that code touches MUST NOT take the name or the tag, and `@unread` on such a field is a finding of its own.
- **Line:** other ranges and fields that code names MAY share the line. One refused range refuses every range of the line.
- **Source:** the tree has no unmapped unit and no `INCLUDE_ASM`, and the source of every code unit of `units.tsv` is in it. Units outside the source folder, such as an SDK, are read too. The struct is named, one file defines it, once in each edition, and the range is in no union and no struct written in place.
- **Offset:** it follows from the type definitions, bitfields and `aligned(N)` included. Any other attribute or an unknown type refuses.
- **Editions:** `#ifdef`, `#ifndef` and `defined()` MAY stand in a body, around a definition or around the `#define` of an array length. The proof works the layout out for every set of the names they ask for, and the range must hold in each edition that has it. A range that moves with the edition needs its own line and name for each offset. A condition on a value (`VERSION == 2`), more than five names, or a field with two types refuses.
- **Dead functions:** an uncalled function may be called through any pointer of its kind, unless no code, string or assembly names it, `symbols.tsv` says it is `local`, no number or second name gives its address, every data unit has its source and no C file includes `asm/`.

`guard/cflow` follows every pointer of the tree through casts, `void *` and integer variables, fields, unions, arguments, results and calls through pointers. It reads each file with the names its own includes give it, and each branch of each conditional the way a build takes it. These refuse a range:

- A pointer to the struct that is read as bytes or numbers, or that takes part in arithmetic as a number.
- A second struct type that the same pointer is read as, when code names a field of it over the range, when it steps from element to element, or when its layout is not known. A global that two files declare with two types is such a pair.
- An index or a step that can leave the field beside the range, or a pointer to a single field that steps by a number not known. A constant index inside its array is fine.
- A pointer to the struct, or an untyped one that becomes one, that no code gives a value. Something sets it by another name, and may read the object as anything. The parameter of a function that nothing calls is such a pointer.
- A pointer that goes to a function with no C source in the tree, to assembly, or to code that this cannot follow. A copy or clear of `sizeof` the whole struct is fine.
- A global object of the struct that no code names, since something else must read it, such as a load from the cartridge. So does an object that `symbols.tsv` does not place, and one with a number or a second linker name inside its bytes.
- A pointer made from a fixed address.
- Any of these on a struct that holds the struct by value. A holder with no name of its own refuses.

Two kinds of pointer count as objects of their own, when the code proves it:

- **Allocators:** a call gives a new object when every path of the function moves a cursor forward over the bytes it gives. All other code that names the cursor or the pool must only move the cursor forward, start it over or measure distances. Two cursors with one start, a cursor that moves back or is saved, and a read of the pool refuse. The size in the call must be a whole number of the struct, as in `n * sizeof(Player)`.
- **Tables in front of a header:** `(Part *)model - model->count` is a table that ends at the header when the count comes from a field of the header's struct alone. The header must not step, be read as bytes or as a part, or have a second kind of table. A global header with nothing known in front refuses. A range of the header itself stays refused.

The proof takes it that no code uses an object after its pool starts over, and that cursors which start at different places of one pool never cross. It does not check either.

A function that nothing names may be called through any pointer with as many arguments, unless every value of that pointer is a function the tree names. A field at the same offset of an unrelated struct refuses nothing. The proof takes an index into an array that does not stand beside the range to stay inside that array, and it does not see DMA. The value that data gives a range is not a read.

## Inline assembly

[Inline assembly](InlineAsm.md) says which assembly is no cheat: listed hardware instructions, listed hand-written routines and the `INCLUDE_ASM` scaffolding.

## Budgets

- A cheat rule, `style.authenticity`, `style.machine-name` and `structure.stub-file` MUST NOT take a budget above zero.
- The rules `structure.view-struct`, `structure.header-pad-struct` and `naming.placeholder-field` MAY take a budget in `[guard.budget]`, so a legacy tree ratchets them down.
- A finding under budget MUST still hold phase 2 open. Phase 2 reports each of these rules by name.
- Phase 3 MUST count only the `cheat.` rules as cheats.
