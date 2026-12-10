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
| Strict first | Start strict, loosen later | Loosening is backwards compatible, tightening is not |

## Open questions

1. **Scope of overrides:** dynamic (override sees locals of the included template, current)
   or lexical (only the include site)?
2. **Indentation of overrides** for code generation: dedent block content and re-indent it
   at the block's position?
3. **Argument grammar:** tuple targets (`for k, v in …`), `include … with {...} only`.
4. **Error hint** for a missing `endinclude`: suggest `{% include "x" ! %}`.
5. **Template store:** `(name, version, variant)`, pinned versions, backends (files, git, DB),
   record which template versions produced an output.
6. **Macros / reusable fragments** and their scope rules.
7. **Converter** Jinja → jinjo, with a report of constructs it cannot translate safely;
   differential tests (render with Jinja and jinjo, compare).
8. **Sandboxing** for templates edited by many people (from a DB).
