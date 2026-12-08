"""Test-side Windows helpers for the fake ssh of a Windows host (tests/fake_ssh_windows).

`split_command_line` is the inverse of `subprocess.list2cmdline`: the Microsoft C runtime rules
(2n backslashes + quote -> n backslashes and a quote toggle; 2n+1 backslashes + quote -> n
backslashes and a literal quote; other backslashes literal; space and tab split outside quotes;
inside quotes a doubled quote is one literal quote). `shlex` cannot do this.

`decode_header` reads the first stdin line of a Windows call (docs/architecture.md 7.2 point 2):
four fields separated by one space, ASCII, closed by "\\n":
    <base64 exe> <base64 args> <base64 cwd or "-"> <marker>
exe, args and cwd are UTF-8 in base64; args is the one Windows command-line string of the program
(without the program name); the marker has the form hccs-<32 hex>.
"""
import base64
import re

MARKER = re.compile(r"hccs-[0-9a-f]{32}")


def split_command_line(text):
    args, cur, has, inq, i, n = [], [], False, False, 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            j = i
            while j < n and text[j] == "\\":
                j += 1
            k = j - i
            has = True
            if j < n and text[j] == '"':
                cur.append("\\" * (k // 2))
                if k % 2:
                    cur.append('"')
                    j += 1
            else:
                cur.append("\\" * k)
            i = j
        elif c == '"':
            has = True
            if inq and i + 1 < n and text[i + 1] == '"':
                cur.append('"')
                i += 2
            else:
                inq = not inq
                i += 1
        elif c in " \t" and not inq:
            if has:
                args.append("".join(cur))
                cur, has = [], False
            i += 1
        else:
            cur.append(c)
            has = True
            i += 1
    if has:
        args.append("".join(cur))
    return args


def decode_header(line):
    """(exe, args string, cwd or None, marker) of a header line (bytes or str, with or without "\\n")."""
    if isinstance(line, bytes):
        line = line.decode("ascii")
    fields = line.strip("\r\n").split(" ")
    assert len(fields) == 4, "a header has four space-separated fields: %r" % line
    exe, args, cwd, marker = fields
    assert MARKER.fullmatch(marker), marker

    def d(s):
        return base64.b64decode(s, validate=True).decode("utf-8")

    return d(exe), d(args), None if cwd == "-" else d(cwd), marker
