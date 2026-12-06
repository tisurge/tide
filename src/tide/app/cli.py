"""Console entry point. Imports the application only after setting its data directory."""
import os
import sys
from pathlib import Path


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError):
                pass


def _run_main(serve_callback=None):
    if len(sys.argv) == 2 and sys.argv[1] in ('--version', '-V'):
        from tide import __version__
        print('tide ' + __version__)
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == '_register-skill':
        from tide.app.installation import register_external_skill
        return register_external_skill(sys.argv[2])
    if len(sys.argv) > 1 and sys.argv[1] == 'update':
        from tide.app.installation import main as update
        return update(sys.argv[2:])

    def run_skill(argv):
        from tide.app.skill_cli import main as skill_main
        return skill_main(argv)

    if len(sys.argv) > 1 and sys.argv[1] == 'skill':
        return run_skill(sys.argv[2:])

    from tide.app.cli_locale import Parser, preferred
    Parser.language = preferred()
    parser = Parser(description='tide · Discover your next worthwhile question')
    parser.epilog = 'Run tide update to upgrade the managed CLI, Web UI and Skills together.'
    parser.add_argument('--port', type=int, default=None, help='Local port; use 0 to choose an available port')
    parser.add_argument('--no-browser', action='store_true', help='Print the URL without opening a browser')
    parser.add_argument('--data-dir', help='Configuration and cache directory')
    from tide import __version__
    parser.add_argument('--version', action='version', version='tide ' + __version__)
    args, command = parser.parse_known_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        parser.error('The port must be between 0 and 65535')
    if args.data_dir:
        os.environ['TIDE_DATA_DIR'] = str(Path(args.data_dir).expanduser().resolve())
    if command:
        if command[0] not in (
            'cache', 'preferences', 'jobs', 'cancel-job', 'config', 'show', 'status',
            'refill', 'warmup', 'prepare', 'publish', 'get', 'start', 'feedback',
            'todos', 'list', 'doctor', 'diagnostics', 'profile',
        ):
            parser.error('Unknown command: ' + command[0])
        return run_skill(command)
    if serve_callback is None:
        parser.error('Web server entrypoint is not available in this invocation.')
    try:
        serve_callback(4187 if args.port is None else args.port, open_browser=not args.no_browser, auto_port=args.port is None)
    except OSError as e:
        parser.exit(1, f'Could not start the local server: {e.strerror or e}. Use --port 0 to select an available port.\n')
    return 0


def main(serve_callback=None):
    _configure_stdio()
    try:
        return _run_main(serve_callback=serve_callback)
    except BrokenPipeError:
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
