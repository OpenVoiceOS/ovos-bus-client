# Command line tools

<!-- agent-hint
covers: ovos-speak, ovos-say-to, ovos-ask, ovos-wait-for, ovos-bus, ovos-listen, ovos-stop, ovos-status, ovos-simple-cli, their arguments, messages and exit codes
source: ovos_bus_client/scripts.py, pyproject.toml
generated: no
verify: python3 docs/check_examples.py
see: configuration.md, messages.md
-->

The package installs nine commands. Each one connects to the bus, does one thing and closes. They read the server address from the [configuration](configuration.md#server-address).

| Command | Message |
|---|---|
| `ovos-speak {utterance} [lang]` | `speak` with `utterance` and `lang` |
| `ovos-say-to {utterance} [lang]` | `recognizer_loop:utterance` with `utterances` and `lang` |
| `ovos-ask {utterance} [lang]` | The same as `ovos-say-to`, then waits for the answer |
| `ovos-wait-for {type}` | None. Waits for a message of that type |
| `ovos-bus {emit, listen}` | The one you give, or none |
| `ovos-listen` | `mycroft.mic.listen` |
| `ovos-stop` | `mycroft.stop` |
| `ovos-status [service ...]` | `mycroft.<service>.is_ready` for each service |
| `ovos-simple-cli [lang]` | One `recognizer_loop:utterance` for each line you type |

Without `lang`, the commands use `lang` from the configuration, then `en-us`.

```bash
ovos-speak "hello there"
ovos-say-to "que horas são" pt-pt
ovos-listen
ovos-simple-cli pt-pt
```

`ovos-say-to` sends the message that speech recognition sends, so the intent pipeline handles it. `ovos-listen` starts the listener as the wake word does.

`ovos-simple-cli` shows the prompt `Say:`. Type `:exit` or press Ctrl-C to stop. It puts the default session in the context of each line. It does not show the answers.

## Ask and check

`ovos-ask` sends an utterance and prints each answer on a line. It ends when the utterance is handled.

```bash
ovos-ask "what time is it" --skill date-time --expect "o'clock"
```

`--skill` and `--expect` are checks. The skill_id, or one of the answers, must have the text in it. Upper and lower case are the same. The exit code is 1 when a check fails, when no skill understood the utterance, or when it was not handled in `--timeout` seconds (default 30).

When a skill asks something back, `ovos-ask` ends too. The next `ovos-ask` is the answer:

```bash
ovos-ask "make some tea" --expect "what kind"
ovos-ask "earl grey" --expect "earl grey tea"
```

It prints the text that OVOS says, not the sound. The voice can still be speaking when the command ends. Only messages of the default session count, so a satellite that talks at the same time is not in the way.

## Wait for a message

`ovos-wait-for` prints the first message of a type as JSON. `--match` is a text that the data must have in it. The exit code is 1 when the message did not come in `--timeout` seconds (default 30).

Each command is a program of its own, and does not see what was sent before it started. Put the command that starts it all after `--`. It runs when the wait has begun:

```bash
ovos-wait-for ovos.utterance.speak --match "o'clock" -- ovos-say-to "what time is it"
```

## See and send messages

```bash
ovos-bus emit my.message '{"answer": 42}'
ovos-bus listen 'ovos.utterance.*'
ovos-bus listen -n 1 my.message
```

`ovos-bus listen` prints each frame as it came, one on each line, until Ctrl-C or `-n` messages. A message that is sent under [both its names](namespace-migration.md) is printed two times.

## Is it ready

```bash
ovos-status --wait 60 && ovos-ask "what time is it"
```

Without names, `ovos-status` asks `skills`, `audio` and `voice`. The exit code is 0 when all of them are ready. `--wait` asks again until they are, or the seconds have passed.

## Errors

- `-h` or `--help` prints the usage and exits with code 0.
- With a wrong number of arguments, `ovos-speak`, `ovos-say-to` and `ovos-simple-cli` print the usage.
- `ovos-speak`, `ovos-say-to` and the other commands then exit with code 2. `ovos-simple-cli` does not.
- `ovos-listen` and `ovos-stop` ignore extra arguments.
- When the bus does not answer in 10 seconds, the command prints an error and exits with code 1.

## In a program

For one message from a script, use [`send`](client.md#one-shot-send). For more, build a [client](client.md).

---
[← Prev](scheduler.md) · [Home](index.md) · [Next →](patterns.md)
