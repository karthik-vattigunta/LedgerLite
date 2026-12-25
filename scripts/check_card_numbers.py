"""Fail if anything that looks like a payment card number (PAN) is in the repo.

PCI DSS: card numbers must never be in source control, not even test ones.
A "card-like number" = 13 to 19 digits (spaces or dashes allowed between them),
starting with 2-6 (the card networks), that passes the Luhn checksum.

Run:  uv run python scripts/check_card_numbers.py      (exit 1 if any found)
"""

import re
import subprocess
import sys

# 13-19 digits, optionally split by single spaces or dashes ("4111 1111 ...").
# The lookarounds stop us from matching digits inside longer words or hashes.
CANDIDATE = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")


def luhn_ok(digits: str) -> bool:
    """The Luhn checksum every real card number passes.

    From the right: double every second digit, subtract 9 if it is over 9,
    add everything up. A valid card number gives a total divisible by 10.
    """
    total = 0
    for position, char in enumerate(reversed(digits)):
        d = int(char)
        if position % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def find_card_numbers(text: str) -> list[str]:
    found = []
    for match in CANDIDATE.finditer(text):
        digits = re.sub(r"[ -]", "", match.group())
        if 13 <= len(digits) <= 19 and digits[0] in "23456" and luhn_ok(digits):
            found.append(digits)
    return found


def mask(pan: str) -> str:
    """Never print a full card number, not even in a CI log."""
    return pan[:6] + "*" * (len(pan) - 10) + pan[-4:]


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], capture_output=True, text=True, check=True
    )
    return out.stdout.splitlines()


def main() -> int:
    problems = 0
    for path in tracked_files():
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.readlines()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue  # binary or deleted file: skip
        for number, line in enumerate(lines, start=1):
            for pan in find_card_numbers(line):
                print(f"{path}:{number}: card-like number {mask(pan)}")
                problems += 1
    if problems:
        print(f"\nFAIL: {problems} card-like number(s) found. Use tokens, never PANs.")
        return 1
    print("OK: no card-like numbers found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
