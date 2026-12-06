#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def main():
    """Run administrative tasks."""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    command_line = sys.argv.copy()
    if (
        len(command_line) >= 2
        and command_line[1] == 'runserver'
        and (len(command_line) == 2 or command_line[2].startswith('-'))
    ):
        command_line.insert(2, '127.0.0.1:8000')

    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(command_line)


if __name__ == '__main__':
    main()
