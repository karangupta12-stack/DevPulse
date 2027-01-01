"""Django test entry point reserved for the isolated launcher."""
import sys
import os
import re

from .guard import IsolationError


def main():
    try:
        if (os.environ.get("DJANGO_SETTINGS_MODULE") != "test_infrastructure.settings"
                or any(not re.fullmatch(r"[A-Za-z0-9_.]+", label) for label in sys.argv[1:])):
            raise IsolationError("Unsafe test entry configuration")
        from django.core.management import execute_from_command_line
        execute_from_command_line(["manage.py", "test", *sys.argv[1:]])
    except IsolationError:
        print("Disposable test identity could not be verified.", file=sys.stderr)
        return 86
    return 0


if __name__ == "__main__":
    sys.exit(main())
