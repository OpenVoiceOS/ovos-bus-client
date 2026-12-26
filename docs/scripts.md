# Command line tools

<!-- agent-hint
covers: ovos-speak, ovos-say-to, ovos-listen, ovos-simple-cli, their arguments, messages and exit codes
source: ovos_bus_client/scripts.py, pyproject.toml
generated: no
verify: python3 docs/check_examples.py
see: configuration.md, messages.md
-->

The package installs four commands. Each one connects to the bus, sends a message and closes. They read the server address from the [configuration](configuration.md#server-address).

| Command | Message |
|---|---|
| `ovos-speak {utterance} [lang]` | `speak` with `utterance` and `lang` |
| `ovos-say-to {utterance} [lang]` | `recognizer_loop:utterance` with `utterances` and `lang` |
| `ovos-listen` | `mycroft.mic.listen` |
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

## Errors

- `-h` or `--help` prints the usage and exits with code 0.
- With a wrong number of arguments, `ovos-speak`, `ovos-say-to` and `ovos-simple-cli` print the usage.
- `ovos-speak` and `ovos-say-to` then exit with code 2.
- `ovos-listen` ignores extra arguments.
- When the bus does not answer in 10 seconds, the command prints an error and exits with code 1.

## In a program

For one message from a script, use [`send`](client.md#one-shot-send). For more, build a [client](client.md).

---
[← Prev](scheduler.md) · [Home](index.md) · [Next →](patterns.md)
