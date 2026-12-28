# Durable clarification screen

Baseline 593fd99. Follow [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
for persistent wait identifiers and [SQLite transactions](https://sqlite.org/lang_transaction.html)
for a single-writer transition. Reuse Argo's [delegation checkpoint](../argo/daemon.py)
and existing [question boundary](attention_protocol.md). Compare on temporary
databases before adopting the prototype.

The transient control uses Questions.handler and new in-memory instances
after restarts. The candidate uses a single SQLite transaction to park an
opt-in standalone daemon goal and another to deliver a tool receipt to
the exact checkpoint. Compare uninterrupted delivery, restart while waiting,
duplicate delivery after an acknowledged or lost reply, wrong session,
expiry and cancellation. Terminate a process without cleanup after parking
and after committing an answer. Reopen the database and race independent
connections. Require one recoverable receipt per valid reply, better
restart delivery, no second claim, no authorization side effects, no
revival after cancellation or expiry. Record outcomes, never reply text.
Check stale worker leases, pause handling, session isolation, unsupported
batches and a subsequent dangerous action separately in regression tests.
No model-quality or timing claim. Existing interactive chat stays transient.
