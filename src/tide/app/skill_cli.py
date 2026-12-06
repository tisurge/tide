"""JSON command surface for the skill; works without starting the web application."""
from tide.core.clients import SESSION_SOURCES
import argparse
import json
import sys
from pathlib import Path


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try: stream.reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError): pass


def _main(argv=None):
    _configure_stdio()
    from tide.app.cli_locale import Parser, preferred
    language=preferred(argv);Parser.language=language
    parser = Parser(description='tide Skill: cached cards, deduplicated delivery and detached background preparation. No web server required.')
    parser.add_argument('--data-dir', help='Skill state directory; defaults to skill/ under the shared data directory')
    parser.add_argument('--settings-dir', help='Shared configuration directory')
    parser.add_argument('--agent', help='Invoking Skill host; applies only to this invocation')
    commands = parser.add_subparsers(dest='command', required=True)
    config = commands.add_parser('config', help='Read and edit shared configuration')
    config_commands = config.add_subparsers(dest='config_command', required=True)
    config_commands.add_parser('get')
    setting = config_commands.add_parser('set')
    setting.add_argument('key')
    setting.add_argument('value', help='JSON value or plain string')
    setting.add_argument('--revision', type=int)
    prefs = commands.add_parser('preferences', help='Save explicit recommendation preferences')
    prefs.add_argument('action', choices=['list','add','remove'])
    prefs.add_argument('--effect', choices=['prefer','less','exclude'], default='prefer')
    prefs.add_argument('--text')
    jobs = commands.add_parser('jobs', help='View background jobs and execution history')
    jobs.add_argument('--limit', type=int, default=100)
    cancel = commands.add_parser('cancel-job', help='Stop a background job; keep existing cards')
    cancel.add_argument('id')
    cache = commands.add_parser('cache', help='Inspect or clear Tide caches; original sessions are never deleted')
    cache.add_argument('action', choices=['status','clear'])
    cache.add_argument('--only', nargs='+', choices=['recommendations','sessions','sources','runs'], help='Clear only the selected data categories')
    cache.add_argument('--all', action='store_true', help='Select every Tide cache category (default)')
    cache.add_argument('--yes', action='store_true', help='Confirm the displayed destructive cache-clear operation')
    cache.add_argument('--dry-run', action='store_true', help='Preview without clearing anything')
    health = commands.add_parser('doctor', help='Check runtime, configuration and provider capabilities without scanning sessions')
    health.add_argument('--agent', default=argparse.SUPPRESS)
    health.add_argument('--connect', action='store_true', help='Send one model probe (may consume quota); no private data is sent')
    health.add_argument('--runtime-only', action='store_true', help='Check packaged imports only, for installers')
    commands.add_parser('diagnostics', help='Print a sanitized support report without paths, titles, identifiers or credentials')
    profile = commands.add_parser('profile', help='Apply explicit generation budgets; never starts generation')
    profile.add_argument('name', choices=['light','standard'])
    prepare = commands.add_parser('prepare', help='Collect bounded evidence for the current assistant')
    prepare.add_argument('--project', default='.', help='Use sessions from this directory and its children')
    prepare.add_argument('--history', choices=['project', 'all', 'off'], default='project')
    prepare.add_argument('--external', choices=['cached', 'refresh', 'off'], default='cached')
    prepare.add_argument('--limit', type=int, choices=range(1, 19), default=12)
    prepare.add_argument('--mode', choices=['auto', 'learn', 'tasks'], default='auto')
    prepare.add_argument('--context-file', help='A small JSON excerpt of user/assistant messages')
    prepare.add_argument('--materials-file', help='JSON excerpts from public sources already read by the assistant')
    prepare.add_argument('--source', action='append', choices=SESSION_SOURCES)
    for name in ('show', 'refill', 'status'):
        command = commands.add_parser(name, help={'show': 'Deliver unseen cached cards and replenish low stock in the background',
                                                  'refill': 'Start background preparation', 'status': 'Show available stock and background status'}[name])
        command.add_argument('--agent', default=argparse.SUPPRESS, help='Invoking Skill host; not a session-source filter')
        command.add_argument('--project')
        command.add_argument('--history', choices=['project', 'all', 'off'])
        command.add_argument('--external', choices=['cached', 'refresh', 'off'], default='cached')
        command.add_argument('--mode', choices=['auto', 'learn', 'tasks'])
        command.add_argument('--type', dest='types', action='append', choices=['knowledge','artifact','todo'])
        command.add_argument('--topic', dest='topics', action='append')
        command.add_argument('--exclude-topic', dest='exclude_topics', action='append')
        command.add_argument('--language', choices=['auto','zh-CN','en'])
        command.add_argument('--user-message', help='The substantive request for this batch, in the original user language')
        command.add_argument('--current-context', help='Brief current discussion background; a soft relevance signal')
        command.add_argument('--conversation-language', choices=['zh-CN','en'], help='Language observed by the invoking host, without asking the user')
        command.add_argument('--source', action='append', choices=SESSION_SOURCES)
        command.add_argument('--context-file')
        command.add_argument('--materials-file')
        command.add_argument('--limit', '--count', type=int, choices=range(1, 21))
        if name == 'show':
            command.add_argument('--request-id', help='Reuse this ID when retrying to return the same cards')
            command.add_argument('--format', choices=['json', 'display'], default='json',
                                 help='display returns formatted text and choice IDs; json returns the full result')
            command.add_argument('--localized-status', action='store_true', help='Render empty-delivery explanations in the recommendation language for chat hosts')
            command.add_argument('--wait', type=int, choices=range(0, 1201), metavar='SECONDS', default=None,
                                 help='Wait for first cards on empty cache (0–1200 seconds; default: 1200 for display, 0 for JSON)')
            command.add_argument('--no-refill', action='store_true', help='Use cached cards without refill or task refresh')
            command.add_argument('--keep-alive', action='store_true',
                                 help='Flush delivery immediately, then keep this command alive for its background jobs (desktop hosts)')
            command.add_argument('--min-ready', type=int, help='With --wait, deliver as soon as this many cards are ready (1 to count)')
    warmup = commands.add_parser('warmup', help='Prepare initial recommendations during setup without consuming cards')
    warmup.add_argument('--agent', default=argparse.SUPPRESS, help='Invoking Skill host; not a session-source filter')
    warmup.add_argument('--project')
    warmup.add_argument('--history', choices=['project', 'all', 'off'])
    warmup.add_argument('--external', choices=['cached', 'refresh', 'off'], default='cached')
    warmup.add_argument('--mode', choices=['auto', 'learn', 'tasks'])
    warmup.add_argument('--type', choices=['any', 'reading', 'knowledge', 'artifact', 'skill', 'todo'], default='any')
    warmup.add_argument('--topic', help='Optional topic or intent focus')
    warmup.add_argument('--exclude-topic', action='append', help='Topic to avoid in this warmup')
    warmup.add_argument('--count', '--limit', dest='limit', type=int, default=None)
    warmup.add_argument('--language', choices=['auto', 'zh-CN', 'en'])
    warmup.add_argument('--conversation-language', choices=['zh-CN', 'en'], help='Language observed by the invoking host, without asking the user')
    warmup.add_argument('--source', action='append', choices=SESSION_SOURCES)
    warmup.add_argument('--min-ready', type=int, default=None, help='Initial ready count before returning (default: min(10, stockTarget); background continues to stockTarget)')
    warmup.add_argument('--wait', type=int, choices=range(0, 1201), metavar='SECONDS', default=900,
                        help='Maximum foreground wait for initial cards (0–1200 seconds; default: 900)')
    warmup.add_argument('--localized-status', action='store_true', help='Render summary in the resolved recommendation language')
    warmup.add_argument('--keep-alive', action='store_true',
                        help='Flush warmup result immediately at min-ready, then keep this command alive for background replenishment (desktop hosts)')
    worker = commands.add_parser('_worker', help=argparse.SUPPRESS)
    worker.add_argument('--job', required=True)
    todo_worker = commands.add_parser('_todo-worker', help=argparse.SUPPRESS)
    todo_worker.add_argument('--job', required=True)
    todos = commands.add_parser('todos', help='List session tasks and scope; optionally refresh in the background')
    todos.add_argument('--project', default=None)
    todos.add_argument('--history', choices=['project','all','off'], default=None)
    todos.add_argument('--source', action='append', choices=SESSION_SOURCES)
    todos.add_argument('--agent', default=argparse.SUPPRESS)
    todos.add_argument('--refresh', action='store_true')
    todos.add_argument('--closed', action='store_true')
    publish = commands.add_parser('publish', help='Validate and save candidates locally')
    publish.add_argument('--batch', required=True)
    publish.add_argument('--input', required=True, help='JSON file containing a candidates array')
    listing = commands.add_parser('list', help='Read recommendation history or deferred cards')
    listing.add_argument('--later', action='store_true')
    listing.add_argument('--limit', type=int, choices=range(1, 31), default=5)
    for name in ('get', 'start'):
        command = commands.add_parser(name, help='Read one recommendation' if name == 'get' else 'Prepare a workspace for a selected task without executing it')
        command.add_argument('--agent', default=argparse.SUPPRESS)
        command.add_argument('--project', default=None)
        command.add_argument('id')
    feedback = commands.add_parser('feedback', help='Save explicit user feedback')
    feedback.add_argument('id')
    feedback.add_argument('value', choices=['liked', 'dismissed', 'known', 'later', 'resume', 'clear', 'tried',
                                           'enjoyed', 'disappointed', 'adopted', 'needsWork', 'engaged', 'deep', 'done', 'cancel', 'started'])
    feedback.add_argument('--until', help='Task deferral time in ISO 8601 with a timezone')
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv or ['show'])
    delivery = None
    from tide.core.job_registry import reset_job_ownership
    reset_job_ownership()
    try:
        from tide.core.settings import data_directory
        from tide import __version__
        base = data_directory()
        state = Path(args.data_dir).expanduser().resolve() if args.data_dir else base/'skill'
        settings = Path(args.settings_dir).expanduser().resolve() if args.settings_dir else base
        if args.command == 'cache':
            from tide.app.application import Application
            from tide.core.cache_control import CONFIRM
            app = Application(settings,state)
            if args.all and args.only: raise ValueError('Use either --all or --only, not both.')
            result = app.cache_preview(args.only)
            if args.action == 'clear' and not args.dry_run:
                print(result['warning'], file=sys.stderr)
                print('Selected: '+', '.join(result['selected']), file=sys.stderr)
                confirmed = args.yes
                if not confirmed and sys.stdin.isatty():
                    print('Type '+CONFIRM+' to continue: ', end='', file=sys.stderr, flush=True)
                    confirmed = input().strip() == CONFIRM
                if not confirmed:
                    print(json.dumps({**result,'cleared':False,'message':'Not confirmed; nothing was cleared. Use --yes only after reviewing the warning.'}))
                    return 1
                result = app.clear_cache(CONFIRM, result['selected'])
        elif args.command == 'preferences':
            from tide.core.settings import SettingsStore
            config_store = SettingsStore(settings)
            result = (config_store.get() if args.action == 'list' else config_store.preference(args.effect, args.text, args.action == 'remove'))
            result = {'recommendationPreferences': result['recommendationPreferences'], 'revision': result['revision']}
        elif args.command == 'config':
            from tide.core.settings import SettingsStore
            config_store = SettingsStore(settings)
            if args.config_command == 'get':
                result = config_store.get()
            else:
                try: value = json.loads(args.value)
                except json.JSONDecodeError: value = args.value
                result = config_store.set(args.key, value, args.revision)
        elif args.command == 'doctor':
            if args.connect and args.runtime_only: raise ValueError('Choose --connect or --runtime-only.')
            from tide.app.diagnostics import doctor
            result = doctor(settings, state, args.connect, args.runtime_only, agent=args.agent)
        elif args.command == 'diagnostics':
            from tide.app.diagnostics import support_report
            result = support_report(settings, state)
        elif args.command == 'profile':
            from tide.core.settings import SettingsStore, DEFAULTS
            limits = {'stockTarget': 5, 'maxWaves': 2, 'maxCallsPerJob': 40} if args.name == 'light' else dict(DEFAULTS['generation'])
            cfg = SettingsStore(settings).update({'generation':limits, 'dailyLimit':4 if args.name == 'light' else None})
            result = {'profile':args.name, 'generation':cfg['generation'], 'dailyLimit':cfg['dailyLimit']}
        else:
            from tide.sessions.supplied_inputs import load_input
            from tide.app.application import Application
            app = Application(settings,state)
            if args.command == 'jobs':
                result = app.jobs(args.limit)
            elif args.command == 'cancel-job':
                result = app.cancel_job(args.id)
            elif args.command in ('todos','_todo-worker'):
                if args.command == '_todo-worker':
                    from tide.core.job_registry import worker_execution
                    with worker_execution(app.todos, args.command, args.job):
                        app.todos.run_job(args.job)
                    return 0
                if args.command == 'todos':
                    request = app.request({'project':args.project,'history':args.history,'sources':args.source,'agent':args.agent})
                    if args.refresh: app.todos.refresh(request)
                    result = app.todos.listing(request, args.closed)
            elif args.command in ('show', 'refill', 'status', '_worker'):
                store = app.feed
                if args.command == '_worker':
                    from tide.core.job_registry import worker_execution
                    with worker_execution(store, args.command, args.job):
                        store.run_job(args.job)
                    return 0
                request = {'project': args.project, 'history': args.history, 'external': args.external,
                           'mode': args.mode, 'sources': args.source, 'count': args.limit,
                           'types': args.types, 'topics': args.topics, 'excludeTopics': args.exclude_topics,
                           'language': args.language, 'userMessage':args.user_message, 'currentContext':args.current_context,
                           'conversationLanguage':args.conversation_language, 'agent':args.agent}
                if args.context_file: request['context'] = load_input(args.context_file)
                if args.materials_file: request['materials'] = load_input(args.materials_file)
                if args.command == 'show':
                    if args.wait is None: args.wait = 1200 if args.format == 'display' and not args.no_refill else 0
                    if args.min_ready is not None and not args.wait: raise ValueError('--min-ready requires --wait.')
                    defer_warm = bool(getattr(args, 'keep_alive', False))
                    if args.wait:
                        _stage_labels = {
                            'analyzing_sessions': 'analyzing session history',
                            'collecting_sources': 'searching public sources',
                            'screening_materials': 'screening candidate sources',
                            'generating_cards': 'drafting and reviewing recommendations',
                            'scanning_todos': 'scanning open tasks',
                            'preparing': 'preparing recommendations',
                        }
                        def progress(result):
                            stage_text = _stage_labels.get(result.get('waitStage'), 'preparing recommendations')
                            target = result.get('waitTarget') or (result.get('refill') or {}).get('target') or 100
                            if result.get('coldStart'):
                                lead = (f"Cold start (first-time setup only; later /tide calls return instantly from local cache once the {target}-card reserve fills) — "
                                        f"stage: {stage_text}")
                            else:
                                lead = f"Warming local reserve (target {target}) — stage: {stage_text}"
                            print(f"TIDE_WAIT: {lead}; "
                                  f"{result['waitAvailable']}/{result['waitThreshold']} ready. "
                                  f"Keep polling this process until cards are returned or a terminal error occurs; do not end the turn while it runs.", file=sys.stderr, flush=True)
                        result = app.recommend_wait(request, args.request_id, not args.no_refill, args.wait, progress, args.min_ready, defer_high_stock_refill=defer_warm)
                    else:
                        result = app.recommend(request, args.request_id, not args.no_refill, defer_high_stock_refill=defer_warm)
                    delivery = result
                    if args.format == 'display':
                        from tide.app.skill_display import display_result
                        result = display_result(result if result.get('cards') or args.localized_status else {**result, 'language':'en'})
                elif args.command == 'refill': result = app.refill(request)
                else:
                    from tide.app.skill_display import status_summary
                    result = app.status(request)
                    result = {'summary': status_summary(result), **result}
            elif args.command == 'warmup':
                store = app.feed
                request = {'project': args.project, 'history': args.history, 'external': args.external,
                           'mode': args.mode, 'type': args.type, 'topic': args.topic,
                           'excludeTopics': args.exclude_topic, 'limit': args.limit,
                           'sources': args.source, 'language': args.language,
                           'conversationLanguage': args.conversation_language,
                           'agent': getattr(args, 'agent', None)}
                def warmup_progress(state_info):
                    prefix = 'TIDE_WAIT: ' if getattr(args, 'agent', None) or args.keep_alive else ''
                    tail = (' Keep polling this process until initial warmup completes or stops; do not end the turn while it runs.'
                            if prefix else '...')
                    print(f"{prefix}Preparing initial recommendations; "
                          f"{state_info['available']}/{state_info['readyTarget']} ready "
                          f"(background target: {state_info['stockTarget']}).{tail}",
                          file=sys.stderr, flush=True)
                result = app.warmup(request, min_ready=args.min_ready, timeout=args.wait,
                                    progress=warmup_progress if args.wait else None)
                from tide.app.skill_display import warmup_summary
                result = {**result, 'summary': warmup_summary(result, localized=args.localized_status)}
                delivery = result
            else:
                store = app.feed
            if args.command == 'prepare':
                result = app.prepare(args.project, args.history, args.external, args.limit, args.mode,
                                       load_input(args.context_file) if args.context_file else None,
                                       load_input(args.materials_file) if args.materials_file else None, args.source)
            elif args.command == 'publish':
                result = app.publish(args.batch, load_input(args.input))
            elif args.command == 'list':
                if args.later:
                    cards = [t for t in reversed(store.state()['cards']) if t.get('deferred')][:args.limit]
                else:
                    cfg_prefs = app.settings.get()['recommendationPreferences']
                    cards = store.visible_history(configured=cfg_prefs, limit=args.limit)
                result = {'cards': cards}
            elif args.command == 'get':
                result = app.get(args.id, agent=getattr(args, 'agent', None), project=getattr(args, 'project', None) or str(Path.cwd()), channel='skill')
            elif args.command == 'start':
                result = app.start(args.id, agent=getattr(args, 'agent', None), project=getattr(args, 'project', None) or str(Path.cwd()), channel='skill')
            elif args.command == 'feedback':
                result = app.feedback(args.id, args.value, args.until)
        from tide.app.localization import diagnostics
        if isinstance(result, dict) and isinstance(result.get('next'), str):
            from tide.app.localization import error as cli_text
            result = {**result, 'next': cli_text(result['next'], 'en')}
        print(json.dumps(diagnostics(result,language), ensure_ascii=False), flush=True)
        if getattr(args, 'keep_alive', False) and delivery:
            from tide.core.host_runtime import owned_delivery_jobs, hold_delivery_jobs
            if args.command == 'show' and owned_delivery_jobs(delivery):
                print('TIDE_DELIVERED: Display the JSON above now. Leave this command running for background preparation; do not wait for it to exit.', file=sys.stderr, flush=True)
                hold_delivery_jobs(app.feed, delivery)
            elif args.command == 'warmup' and delivery.get('backgroundRunning'):
                print('TIDE_WARMED: Initial recommendations are ready. Finish the installation reply now and leave this command running for background replenishment; do not wait for it to exit.', file=sys.stderr, flush=True)
                hold_delivery_jobs(app.feed, delivery)
        if args.command == 'doctor':
            return int(not result['ok'] or (args.connect and result['generationReady'] != 'verified'))
        return 0
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        # Do not print raw input, network responses or credentials in exception traces.
        error = sys.exc_info()[1]
        message = str(error) if isinstance(error, (ValueError, RuntimeError)) and not isinstance(error, json.JSONDecodeError) else "Couldn't read local input or state. Check the JSON, path and permissions."
        from tide.app.localization import error as local_error
        message=local_error(message,language)
        error_result = {'error': message}
        if getattr(args, 'format', None) == 'display':
            error_result['display'] = ('tide could not retrieve cards: ' if language=='en' else 'Tide 暂时无法获取推荐：')+message
        print(json.dumps(error_result, ensure_ascii=False), file=sys.stderr)
        return 1


def main(argv=None):
    _configure_stdio()
    values=(sys.argv[1:] if argv is None else argv) or ['show']
    prefix=argparse.ArgumentParser(add_help=False)
    prefix.add_argument('--data-dir');prefix.add_argument('--settings-dir');prefix.add_argument('--agent')
    opts,rest=prefix.parse_known_args(values)
    # A sandbox marker does not establish which paths or child processes the
    # host permits. Use the normal runtime and report actual operation failures;
    # do not require a host-switch tool that the desktop may not expose.
    try:
        if rest and rest[0] in ('cache','doctor','diagnostics'):
            return _main(values)
        from tide.core.cache_control import activity
        from tide.core.settings import data_directory
        with activity(Path(opts.settings_dir).expanduser() if opts.settings_dir else data_directory()):
            return _main(values)
    except BrokenPipeError:
        return 0
    except ValueError as error:
        print(json.dumps({'error':str(error)}, ensure_ascii=False),file=sys.stderr)
        return 1
    except OSError as error:
        # The activity lease is acquired before _main's error handler. Keep
        # failures here structured too, without exposing raw local paths.
        print(json.dumps({
            'error': "Couldn't access Tide's local state. Check the path and permissions.",
            'code': 'local_state_unavailable',
            'operation': 'activity_lease',
            'errno': error.errno,
        }, ensure_ascii=False), file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
