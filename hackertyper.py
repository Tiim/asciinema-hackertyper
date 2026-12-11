#!/usr/bin/env python3
"""Hacker-typer playback for asciinema casts.

Plays a .cast file (recorded with `asciinema rec --capture-input`) in the
terminal. Whenever the recording reaches a keystroke, playback stops and waits
for you to press any key; everything else (shell output, Claude's responses)
plays automatically.

Keys while playing:  any key except 0-9 = next keystroke(s)   ctrl+c = quit
                     hold 0 = fast-forward auto playback (--boost, default 2x)
                     9 = jump back (--rewind, default 5s of playback time)
                     1-5 = jump to marker 1-5 (asciinema "m" events in the cast)
                     7 = note the current position in <cast>.marks (e.g. to find cuts)
"""
import argparse, bisect, json, os, re, select, sys, termios, time, tty

# terminal noise that the replayed output provokes from the real terminal
NOISE = re.compile(
    r'\x1b\[<[\d;]+[Mm]'        # SGR mouse events (recording enables mouse tracking)
    r'|\x1b\[M...'              # legacy mouse
    r'|\x1b\[[IO]'              # focus in/out
    r'|\x1b\[\?[\d;]*c'         # device attributes reply
    r'|\x1b\[\?[\d;]*\$y'       # DECRPM reply
    r'|\x1b\[\?\d*u'            # kitty keyboard flags reply
    r'|\x1b\[\d+;\d+R'          # cursor position report
    r'|\x1b\][^\x07\x1b]*(\x07|\x1b\\)'  # OSC replies (colors etc.)
    r'|\x1bP[^\x1b]*\x1b\\',     # DCS replies (XTVERSION: "\x1bP>|tmux 3.8\x1b\\")
    re.S)
CTRL_C = ('\x03', '\x1b[99;5u')
RESET = ('\x1b[?2026l\x1b[<u\x1b[>4;0m\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l'
         '\x1b[?2004l\x1b[?1004l\x1b[?2031l\x1b[?1049l\x1b[?25h\x1b[0m\r\n')

BOOST_KEY = '0'
BACK_KEY = '9'
MARKER_KEYS = '12345'
NOTE_KEY = '7'
SYNC = re.compile(r'\x1b\[\?2026[hl]')  # stripped while redrawing so our own sync wrapper isn't ended early
TERM_RESET = '\x1bc'  # RIS: full terminal reset before redrawing from the start
# Terminals send no key-release events, so "held" is inferred from auto-repeat:
# after the first press we wait out the OS repeat delay, then expect repeats
# to keep arriving at the repeat rate.
FIRST_HOLD = 0.6    # covers the initial key-repeat delay
REPEAT_HOLD = 0.15  # max gap between auto-repeated keys


class Booster:
    def __init__(self, factor):
        self.factor = factor
        self.until = 0.0

    def feed(self, s):
        if s and BOOST_KEY in NOISE.sub('', s):
            now = time.monotonic()
            self.until = now + (REPEAT_HOLD if now < self.until else FIRST_HOLD)

    def rate(self):
        return self.factor if time.monotonic() < self.until else 1.0


def load(path):
    with open(path, encoding='utf-8') as f:
        header = json.loads(f.readline())
        events = [json.loads(l) for l in f if l.strip()]
    if header.get('version') == 2:  # absolute times -> intervals
        prev = 0.0
        for e in events:
            e[0], prev = e[0] - prev, e[0]
    return header, events


def is_real_key(data):
    return bool(NOISE.sub('', data))


def is_advance_key(data):
    """Keys that reveal the next keystroke; digits are reserved for playback control."""
    return bool(re.sub(r'[0-9]', '', NOISE.sub('', data)))


def mark_keystrokes(events):
    """Return (frames, markers, sources): frames is a list of (delay, data, wait) for
    output events, markers a list of (frame index, label) for marker events, and
    sources[n] = (cast file line, recording time) of frame n."""
    out, markers, sources, pending_delay, wait_next, t = [], [], [], 0.0, False, 0.0
    for n, (d, kind, data) in enumerate(events):
        pending_delay += d
        t += d
        if kind == 'i':
            wait_next = wait_next or is_real_key(data)
        elif kind == 'o':
            out.append((pending_delay, data, wait_next))
            sources.append((n + 2, t))  # line 1 is the header
            pending_delay, wait_next = 0.0, False
        elif kind == 'm':
            markers.append((len(out), data))
    return out, markers, sources


def is_back_key(data):
    return BACK_KEY in NOISE.sub('', data)


def marker_key(data):
    """Return the marker number (1-based) of the last marker key in data, or None."""
    keys = [c for c in NOISE.sub('', data) if c in MARKER_KEYS]
    return int(keys[-1]) if keys else None


def read_input(fd, timeout):
    r, _, _ = select.select([fd], [], [], timeout)
    if not r:
        return None
    return os.read(fd, 4096).decode('utf-8', 'replace')


def is_ctrl_c(s):
    return bool(s) and s.startswith(CTRL_C)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cast')
    ap.add_argument('-c', '--chunk', type=int, default=1, help='keystrokes revealed per keypress (default 1)')
    ap.add_argument('-i', '--idle-limit', type=float, default=2.0, help='cap pauses in auto playback (s)')
    ap.add_argument('-s', '--speed', type=float, default=1.0, help='auto playback speed multiplier')
    ap.add_argument('-b', '--boost', type=float, default=2.0, help='speed multiplier while 0 is held (default 2)')
    ap.add_argument('-r', '--rewind', type=float, default=5.0, help='seconds to jump back when 9 is pressed (default 5)')
    ap.add_argument('--dry-run', action='store_true', help='list which events wait for a key')
    args = ap.parse_args()

    header, events = load(args.cast)
    frames, markers, sources = mark_keystrokes(events)

    if args.dry_run:
        marker_at = {}
        for m, (idx, label) in enumerate(markers, 1):
            marker_at.setdefault(idx, []).append(f'{m}:{label}')
        for n, (d, data, wait) in enumerate(frames):
            for label in marker_at.get(n, []):
                print(f'----- marker {label}')
            print(f'{n:5d} {"KEY " if wait else "    "}{d:7.3f} {data[:90]!r}')
        print(f'{sum(w for _, _, w in frames)} keystrokes / {len(frames)} frames / {len(markers)} markers')
        return

    term = header.get('term') or {}
    cols, rows = term.get('cols', header.get('width')), term.get('rows', header.get('height'))
    size = os.get_terminal_size()
    if cols and rows and (size.columns < cols or size.lines < rows):
        print(f'warning: recording is {cols}x{rows}, terminal is {size.columns}x{size.lines}. '
              'Press enter to continue anyway.')
        input()

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setraw(fd)
    out = sys.stdout
    credit = 0  # keystrokes we may still reveal without waiting
    boost = Booster(args.boost)
    # playback timeline: ends[n] = time at which frame n is shown (pauses capped like in playback)
    ends, t = [], 0.0
    for delay, _, _ in frames:
        t += min(delay, args.idle_limit)
        ends.append(t)

    def redraw(j):
        """Redraw the screen as it was just before frame j; return j."""
        out.write(TERM_RESET + '\x1b[?2026h' + SYNC.sub('', ''.join(d for _, d, _ in frames[:j]))
                  + '\x1b[?2026l')
        out.flush()
        return j

    notes_path = args.cast + '.marks'

    def note(s, i):
        """If s contains the note key, append the position of frame i (next to be shown)."""
        if not s or NOTE_KEY not in NOISE.sub('', s):
            return
        line, t = sources[i]
        with open(notes_path, 'a', encoding='utf-8') as f:
            f.write(f'line {line}\tt={t:.3f}\tframe {i}\n')

    def jump_target(s, i):
        """Frame index to jump to for input s at frame i, or None to not jump."""
        if not s:
            return None
        m = marker_key(s)
        if m is not None and m <= len(markers):
            return markers[m - 1][0]
        if is_back_key(s):
            now = ends[i - 1] if i else 0.0
            return bisect.bisect_right(ends, now - args.rewind)
        return None

    try:
        i = 0
        while i < len(frames):
            delay, data, wait = frames[i]
            jump = None
            if wait:
                if credit <= 0:
                    while True:  # wait for a real keypress
                        s = read_input(fd, None)
                        if is_ctrl_c(s):
                            return
                        boost.feed(s)
                        note(s, i)
                        jump = jump_target(s, i)
                        if jump is not None or (s and is_advance_key(s)):
                            break
                    credit = args.chunk
                if jump is None:
                    credit -= 1
            else:
                credit = 0
                left = min(delay, args.idle_limit) / args.speed  # at normal speed
                while left > 0:  # sleep, swallowing keypresses (except boost/jump keys)
                    start, rate = time.monotonic(), boost.rate()
                    timeout = left / rate
                    if rate > 1:  # re-check when the boost may expire
                        timeout = min(timeout, max(boost.until - start, 0.0))
                    s = read_input(fd, timeout)
                    if is_ctrl_c(s):
                        return
                    boost.feed(s)
                    note(s, i)
                    jump = jump_target(s, i)
                    if jump is not None:
                        break
                    left -= (time.monotonic() - start) * rate
            if jump is not None:
                i, credit = redraw(jump), 0
                continue
            out.write(data)
            out.flush()
            i += 1
        out.write('\x1b[0m\r\nDemo ended\r\n')
        out.flush()
        swallow(fd, 1.0)
    finally:
        out.write(RESET)
        out.flush()
        swallow(fd, 0.05)  # let late keypresses / terminal replies arrive
        termios.tcflush(fd, termios.TCIFLUSH)
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def swallow(fd, seconds):
    """Read and discard all input for `seconds`."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        read_input(fd, left)


if __name__ == '__main__':
    main()
