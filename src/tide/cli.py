"""Top-level Tide CLI launcher connecting app CLI commands and the Web server."""
import sys
from pathlib import Path

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    from tide.app.cli import main as app_main

    def _serve(port, *, open_browser=True, auto_port=False):
        from tide.web.server import serve
        return serve(port, open_browser=open_browser, auto_port=auto_port)

    return app_main(serve_callback=_serve)


if __name__ == '__main__':
    raise SystemExit(main())
