"""Turn the tail of a failed CI log (on stdin) into GitHub annotations, so the cause is readable without signing in.
GitHub cuts each one at 4 KB: a longer log becomes several, with its long lines shortened."""
import sys

title = sys.argv[1] if len(sys.argv) > 1 else "Failed"
parts = [""]
for line in sys.stdin.read()[-24000:].splitlines():
    line = line[:400]
    if len((parts[-1] + line).encode()) > 3500:
        parts.append("")
    parts[-1] += line + "\n"
for n, text in enumerate(parts[-8:], 1):
    esc = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    print(f"::error title={title}{f' ({n})' if len(parts) > 1 else ''}::{esc}")
