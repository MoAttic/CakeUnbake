# Self Guard

The guard CakeUnbake runs on its own Python source. It uses the Python standard library alone and never ships with the package. `cakeunbake check` guards a decomp. This guard reads only this repository.

## Run it

- `bin/self-guard` runs ruff and every rule below. `bin/lint` runs it together with the format check and mypy.
- `bin/self-guard --shrink` lowers the baseline to the present debt. It never raises a line.
- `bin/self-guard --against <revision>` refuses a baseline that rose since a git revision.
- `bin/self-guard --digest <word>` prints the config entry of a refused word.

`tools/self_guard.toml` is the one config. An unknown key, a missing key or a glob that names no file stops the run.

## Clean code

These rules read the sources and never the tests, except where a line says so.

- `clean.function-lines`: at most 60 lines, the docstring left out.
- `clean.function-statements`: at most 40 statements.
- `clean.cyclomatic`: at most 12 paths. Each branch, loop, handler, case, comprehension part, `and` and `or` adds one.
- `clean.cognitive`: at most 15 points. A break in the flow costs one, and one more for each level around it.
- `clean.nesting`: blocks nest at most 4 deep.
- `clean.parameters`: at most 5, without `self` and `cls`.
- `clean.duplicate-code`: no run of whole statements with 40 or more syntax tokens stands in two places. A copy still counts after its names and values change.
- `clean.repeated-literal`: a string of 4 or more characters stands at most twice in a file.
- `clean.magic-number`: a number in a function other than 0, 1, 2 and 0.5 needs a name.
- `clean.boolean-chain`: at most 2 `and` or 2 `or` in one expression, and never both.
- `clean.ternary`: at most one conditional expression in a statement.
- `clean.file-lines`: at most 400 lines in a source, 500 in a test and 150 in a page.

## Imports

- `graph.module`: a module of the core imports only the modules its record in the config lists.
- `graph.unused-edge`, `graph.unclassified` and `graph.cycle`: the records match the code, and they hold no cycle.
- `graph.package`: a plugin imports the core and no other plugin. The core imports no plugin.
- `graph.climb`: a relative import never leaves its own package.
- `graph.third-party`: sources import the standard library alone.
- `graph.dependency`: the core has no runtime dependency, and a plugin has the core alone.

## Boundary, effects and words

- `boundary.game-name`: no line and no path names a game. The config holds a digest of each name, so it names none.
- `boundary.game-feature`: no identifier, string or path names a feature that one game has.
- `effect.env-forbidden`: only a file of `env_allow` reads the environment.
- `effect.persistent-write`: a write to the disk has a note `@PersistentWrite: <reason>`. The note stands on the call, above its statement, or above or inside its function.
- `effect.write-note`: a note has a reason and speaks for a write.
- `text.marker`: no file holds a marker of unfinished work.
- `text.error-word`: no error message holds a filler word.

## Tests

- `test.escape`: no test skips or expects its own failure.
- `test.sleep`, `test.socket` and `test.env-read`: a test never sleeps, opens a socket or reads the environment.
- `test.cpu-time`: a test takes at most 100 ms of processor time, set up and tear down included. A test over it runs up to twice more and its least time counts. `bin/test` fails on it.

## The baseline

`tools/self_guard.baseline` holds the debt that is older than its rule, as `rule path amount`. The amount is the number of findings, or how far the measures lie over their limits. The findings of ruff stand there too, as `ruff.<code>`.

- A group over its line fails.
- A line above the real amount fails until it is lowered, so each repair shrinks the file.
- The rules `boundary`, `effect`, `graph`, `test` and `text` take no line.
- CI compares the file with the one before the change. A line may appear only for a rule that had none.
