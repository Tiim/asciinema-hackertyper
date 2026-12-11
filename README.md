# asciinema-hackertyper

Replay an [asciinema](https://asciinema.org) recording as if you were typing it live.

Every time the recording reaches a keystroke, playback pauses until you press
any key. Everything else (command output, program responses) plays back on its
own. Mash the keyboard and you appear to type the recorded session perfectly,
which makes it handy for live demos and talks.

## Requirements

- Python 3.8 or newer (no extra packages needed)
- A Unix-like terminal (Linux or macOS; it uses `termios`, so it does not run on native Windows)
- [asciinema](https://docs.asciinema.org/getting-started/) to make the recording

## 1. Record a session

Record with input capture turned on, so the keystrokes end up in the cast file:

```sh
asciinema rec --capture-input demo.cast
```

Do your demo, then exit the shell (`exit` or `Ctrl+D`) to stop recording.

To add markers you can jump to later, press asciinema's marker hotkey during
recording if you configured one, or add `"m"` events to the cast file by hand.

## 2. Play it back

```sh
python3 hackertyper.py demo.cast
```

Or make it executable and run it directly:

```sh
chmod +x hackertyper.py
./hackertyper.py demo.cast
```

Make your terminal at least as large as it was during recording. If it is
smaller, the script warns you and waits for Enter before starting.

## Keys during playback

| Key | Action |
| --- | --- |
| any key except `0`–`9` | Type the next keystroke(s) |
| hold `0` | Fast-forward automatic playback (see `--boost`) |
| `9` | Jump back a few seconds (see `--rewind`) |
| `1`–`5` | Jump to marker 1–5 |
| `7` | Save the current position to `<cast>.marks` |
| `Ctrl+C` | Quit |

Pressing `7` appends a line like `line 123  t=45.678  frame 99` to
`demo.cast.marks`. The line number points into the cast file, so you can use it
to find places to cut or edit the recording.

When the recording ends, the script shows "Demo ended" and restores your terminal.

## Options

| Option | Default | Description |
| --- | --- | --- |
| `-c`, `--chunk N` | `1` | Keystrokes revealed per keypress |
| `-i`, `--idle-limit S` | `2.0` | Longest pause in automatic playback, in seconds |
| `-s`, `--speed X` | `1.0` | Speed multiplier for automatic playback |
| `-b`, `--boost X` | `2.0` | Speed multiplier while `0` is held |
| `-r`, `--rewind S` | `5.0` | Seconds to jump back when `9` is pressed |
| `--dry-run` | | List the frames and which ones wait for a key, then exit |

Example: reveal three keystrokes per keypress and play output twice as fast:

```sh
python3 hackertyper.py -c 3 -s 2 demo.cast
```

## Tips

- Run `--dry-run` first to check that keystrokes were captured. If it reports
  `0 keystrokes`, the recording was made without `--capture-input`.
- Digits are reserved for playback control, so press letters or the space bar to type.
- The script plays recordings in the asciicast v3 format, which asciinema 3 writes by default.

## License

MIT, see [LICENSE](LICENSE).
