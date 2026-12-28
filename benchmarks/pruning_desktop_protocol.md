# Read retention, live summaries and desktop supervision

Baseline 1f4f3ff. Run candidates separately before adoption.

## Retention

Use the [Oh My Pi review](../docs/REFERENCES.md#oh-my-pi) and the
[summary checker](summary_evidence.py). Compare current age-based
microcompaction with removing the earlier of two identical successful
read_file observations before spilling long results. Match call IDs,
arguments and full text. Preserve the recent tail, failures, changed
contents, differing ranges, ambiguous IDs and unknown results. At 16, 24
and 32 reads require fewer estimated tokens, identical evidence availability
and unchanged call/result structure. Keep opt-in pending broader tests.

## Live summaries

Run the existing checker off and on with real ContextManager compaction,
then ask Evren DeepSeek Flash about the final path, limit and failed
validation in synthetic 16, 24 and 32 step histories. Alternate first
policy across lengths. Use temperature zero, at most 12 calls, 600 output
tokens each, six seconds between starts. Record usage, estimated CR,
warnings and exact fields. Stop on provider failure. Require both improved
answer accuracy and no additional false success claims at at most 1.25x
cost to justify a larger replication. This pilot cannot change defaults.

## Desktop

Use the [VS Code command palette](https://code.visualstudio.com/docs/getstarted/userinterface#_command-palette)
and [OpenTelemetry span timing](https://opentelemetry.io/docs/concepts/signals/traces/).
Compare keyboard access to another session from the main toolbar and
availability of relative worker timing under both themes at 960 and 1360 px.
Require fewer key actions on a long session list, exact destination,
draft protection, Escape focus return, no writes or overflow, and no
invented durations for missing timestamps. Preserve existing mission,
approval and chat tests.

### Recovery after first incomplete trial

The process ended after about 121 seconds without metered usage. Preserve
the first report. Run just the 16-step pair once more with a 240 second
deadline per call, four logical calls maximum, recording exception classes
inside the meter. Stop at first failure. Keep all other settings. This
diagnostic pair cannot establish a policy effect.
