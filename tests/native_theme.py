#!/usr/bin/env python3
"""The panel follows a live theme switch without a shell restart.

Run inside the dedicated Test Drive guest. Switches the guest's own theme to
a dark one and a light one with different accents, and asserts the panel's
reported colours track each theme while the shell process keeps its PID —
proof the colours re-bind live rather than at startup. Restores the guest's
original theme afterwards.
"""
import json
import pathlib
import re
import subprocess
import time

def call(*args):
    return subprocess.check_output(['omarchy-shell', 'jankeesvw.tesla.test', *args], text=True).strip()

def shell_pid():
    return subprocess.check_output(['pgrep', '-f', 'quickshell'], text=True).split()

def theme_colours(name):
    # `omarchy theme dir` echoes the display name; on disk the theme lives
    # under its slug ("Catppuccin Latte" -> "catppuccin-latte").
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    colors = None
    for candidate in (pathlib.Path.home() / '.local/share/omarchy/themes' / slug,
                      pathlib.Path('/usr/share/omarchy/themes') / slug,
                      pathlib.Path('/usr/share/omarchy/themes') / name):
        if (candidate / 'colors.toml').exists():
            colors = candidate / 'colors.toml'
            break
    if colors is None:
        return {}
    raw = {}
    for line in colors.read_text().splitlines():
        m = re.match(r'\s*([A-Za-z0-9_-]+)\s*=\s*["\']?(#[0-9A-Fa-f]{6})', line)
        if m:
            raw[m.group(1)] = m.group(2).lower()
    # The same fallbacks the shell's Color singleton applies.
    found = {}
    if 'foreground' in raw or 'color7' in raw:
        found['foreground'] = raw.get('foreground', raw.get('color7'))
    if 'background' in raw or 'color0' in raw:
        found['background'] = raw.get('background', raw.get('color0'))
    if 'accent' in raw or 'color4' in raw:
        found['accent'] = raw.get('accent', raw.get('color4'))
    return found

def luminance(hexcolor):
    r, g, b = (int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b

def set_theme(name):
    subprocess.run(['omarchy', 'theme', 'set', name], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 15
    while time.time() < deadline:
        if subprocess.run(['omarchy', 'theme', 'current'],
                          capture_output=True, text=True).stdout.strip() == name:
            return
        time.sleep(0.3)
    raise AssertionError('theme %r never became current' % name)

original = subprocess.check_output(['omarchy', 'theme', 'current'], text=True).strip()
pid_before = shell_pid()

subprocess.run(['omarchy-shell', 'jankeesvw.tesla', 'open'], check=True)
for _ in range(50):
    if json.loads(call('status'))['opened']:
        break
    time.sleep(0.1)
else:
    raise AssertionError('the panel never opened')

try:
    candidates = []
    listing = subprocess.check_output(['omarchy', 'theme', 'list'], text=True)
    for line in listing.splitlines():
        name = re.sub(r'^\s*\d+\s+', '', line).strip()
        if not name:
            continue
        c = theme_colours(name)
        if {'foreground', 'background', 'accent'} <= set(c):
            candidates.append((name, c))
    dark = [c for c in candidates if luminance(c[1]['background']) <= 0.5]
    light = [c for c in candidates if luminance(c[1]['background']) > 0.5]
    assert dark and light, 'need both a dark and a light theme installed: %r' % (candidates,)
    dark_name, dark_c = dark[0]
    # A light theme whose accent actually differs, or the accent change is untested.
    light_name, light_c = next(((n, c) for n, c in light if c['accent'] != dark_c['accent']), light[0])
    assert light_c['accent'] != dark_c['accent'], \
        'no installed dark/light pair with different accents: %r vs %r' % (dark_c, light_c)

    seen = {}
    for name, expected in ((dark_name, dark_c), (light_name, light_c), (dark_name, dark_c)):
        set_theme(name)
        time.sleep(1.0)  # let the IPC push land and bindings re-evaluate
        actual = json.loads(call('theme'))
        for key in ('foreground', 'background', 'accent'):
            assert actual[key] == expected[key], \
                '%s: panel %s is %r, theme %r says %r: %r' % (name, key, actual[key], name, expected[key], actual)
        assert actual['lightTheme'] == (luminance(expected['background']) > 0.5), \
            '%s: lightTheme %r disagrees with background %r' % (name, actual['lightTheme'], expected['background'])
        seen[name] = actual

    assert seen[dark_name]['accent'] != seen[light_name]['accent'], \
        'the accent never changed: %r' % (seen,)
    assert seen[dark_name]['background'] != seen[light_name]['background'], \
        'dark and light backgrounds never differed: %r' % (seen,)
    assert shell_pid() == pid_before, \
        'the shell restarted (%r -> %r); live following was not exercised' % (pid_before, shell_pid())
    print(json.dumps({'dark': seen[dark_name], 'light': seen[light_name],
                      'shellPidUnchanged': True}, indent=2))
finally:
    set_theme(original)
    subprocess.run(['wtype', '-k', 'Escape'], check=False)
