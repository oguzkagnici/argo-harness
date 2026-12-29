# Automatic method context replication

At b8912aa extend the [Click comparison](click_protocol.md) and
[Aider dependency mapping](https://aider.chat/docs/repomap.html) on
[more-itertools](https://github.com/more-itertools/more-itertools).
Pin four independent parent snapshots and withheld upstream test classes.
Use c629214 for coupled equality and hashing, e6ce1b0 for reverse slices,
6b1907d for peek with no cache, and 67fcf64 for falsey validators.
Require visible and upstream failures on each parent and passes after
inserting just the fixed methods. Keep upstream tests out of all prompts.

Supply the same editable method names, requirements and visible check.
Compare all class methods against an AST traversal from editable methods
plus the initializer. Follow direct self references and implicit builtins
including length and iteration. Use a single proposal for coupled edits.
Run both orders on each case, Evren DeepSeek V4.1 Flash, temperature zero,
1200 completion tokens per request, 16 requests maximum, no retries.
Stop on transport failure or missing usage. Count malformed output as
unresolved. Retain only usage, checks and method names.

Score visible and withheld passes together per case and order. Require no
lost resolutions, both coupled methods repaired together in both orders
and at least 15% lower aggregate estimated peak CR to advance. Even on
success test unknown edit locations and cross-file dependencies separately
before enabling any default. Keep diagnostic retries a separate comparison.
