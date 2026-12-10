# jinjo – design notes

## Why

Pain points with Jinja in code/test generation tools:

1. Composition only via `extends`; `include` cannot override blocks.
2. Values computed inside `for`, blocks, includes, macros never flow up or sideways
   (Jinja's workaround: `namespace()`).
3. `loop` is not passed into includes; macros see no local scope.
4. Writing Jinja extensions is painful (token stream parsing, fixed node classes, codegen).
5. Templates are not versionable; loading from a DB and per-environment variants need
   a lot of glue code.

## Decisions

| Topic | Decision | Reason |
|---|---|---|
| Engine | Own engine, syntax close to Jinja | Freedom in semantics; converter Jinja → jinjo stays possible (Jinja exposes its AST via `env.parse()`) |
| AST | Generic: `Text`, `Output`, `Tag(name, args, body, sections)` | New tags need no new node classes; formatter/linter/converter work for extensions too |
| Extensions | Tags declare their shape, the parser parses | Built-in tags use the same API → the API is proven by `for`, `if`, `include` |
| Execution | Interpreter first | Extensions are plain `render(node, ctx)`; compilation can come later as an optimisation |
| include/embed | One tag: `include`, always closed with `endinclude` | One concept; unambiguous parsing (no dangling `endinclude`) |
| Short form | `!` before `%}` closes any body tag inline | One generic rule instead of an include special case |
| Scope | `set x = v [-> parent\|export]` instead of a separate export tag | One concept "assignment" with an explicit target |
| `if` | Creates no scope | Matches expectations; `for`, `include`, `block` do create one |
| Undefined | Error (use `\| default`) | Silent empty output is dangerous in generated code |
| Expressions | Python syntax, own restricted evaluator; `x \| f` are filters | Free parser; no private attributes, only whitelisted functions |
| Loading | Only a `Loader` protocol (`load(name) -> Source \| None`) + basic loaders + `JinjaLoader` adapter | Where templates come from (variants, versions, DB) is the user's business; existing Jinja loaders keep working |
| Final newline | Kept (Jinja drops it unless `keep_trailing_newline`) | Generated files should end with a newline |
| Converter | Rewrite the source text, analyse with Jinja's parser, validate with jinjo | Formatting and comments survive, diffs stay small, the report doubles as a roadmap |
| Strict first | Start strict, loosen later | Loosening is backwards compatible, tightening is not |

## Open questions

1. **Scope of overrides:** dynamic (override sees locals of the included template, current)
   or lexical (only the include site)?
2. **Indentation of overrides** for code generation: dedent block content and re-indent it
   at the block's position?
3. **Argument grammar:** tuple targets (`for k, v in …`), `include … with {...} only`.
4. **Error hint** for a missing `endinclude`: suggest `{% include "x" ! %}`.
5. **Provenance:** record which templates (origin) produced an output.
6. **Macros / reusable fragments** and their scope rules.
7. **Converter gaps:** what the report on real template collections ranks highest
   (likely `extends`, macros, tests like `is defined`, `for a, b in …`).
8. **Sandboxing** for templates edited by many people (from a DB).
