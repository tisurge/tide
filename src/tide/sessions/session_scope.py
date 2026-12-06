"""Common source/project permissions for background session collection."""
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

_WIN_DRIVE_RE = re.compile(r'^[A-Za-z]:[\\/]')


def _is_windows_abs(value):
    return isinstance(value, str) and bool(_WIN_DRIVE_RE.match(value.strip()))


def canonical_project(cwd, remote=False):
    raw = str(cwd or '').strip()
    if not raw:
        return ''
    if remote:
        if raw.startswith('/'):
            return str(PurePosixPath(raw))
        if _is_windows_abs(raw):
            return str(PureWindowsPath(raw))
        return raw
    try:
        return str(Path(raw).expanduser().resolve())
    except OSError:
        return raw


from tide.core.settings import permitted_sources


def excluded_project(session, cfg):
    cwd=session.get('cwd') or ''
    identifiers={cwd,session.get('projectKey'),session.get('project')}
    is_remote = bool(session.get('remote'))
    host_id = str(session.get('hostId') or '')
    for excluded in cfg.get('excludedProjects',[]):
        if excluded in identifiers:
            return True
        if not cwd or not isinstance(excluded, str):
            continue
        remote_target = excluded
        if is_remote and '::' in excluded:
            host_part, _, rest = excluded.partition('::')
            if host_id and host_part != host_id:
                continue
            remote_target = rest
        if is_remote and remote_target.startswith('/') and cwd.startswith('/'):
            parent = PurePosixPath(remote_target)
            project = PurePosixPath(cwd)
            if project == parent or parent in project.parents:
                return True
        elif is_remote and _is_windows_abs(remote_target) and _is_windows_abs(cwd):
            parent = PureWindowsPath(remote_target)
            project = PureWindowsPath(cwd)
            if project == parent or parent in project.parents:
                return True
        elif not is_remote:
            try:
                expanded = Path(excluded).expanduser()
                if expanded.is_absolute():
                    parent = expanded.resolve()
                    project = Path(cwd).expanduser().resolve()
                    if project == parent or parent in project.parents:
                        return True
            except OSError:
                continue
    return False


def visible_in_settings(session, cfg):
    if session.get('source') not in cfg['sources'] or excluded_project(session, cfg):
        return False
    if session.get('memoryOnly') and not session.get('cwd') and cfg.get('excludedProjects'):
        return False
    if session.get('remote'):
        return bool(cfg.get('remoteSessions') and
                    session.get('hostId', '').removeprefix('ssh:') in cfg.get('remoteHosts', []))
    return True


def allowed(session, request, cfg):
    if (request.get('history','project')=='off'
            or session.get('source') not in permitted_sources(request,cfg)
            or excluded_project(session,cfg)):
        return False
    if session.get('memoryOnly') and not session.get('cwd') and cfg.get('excludedProjects'):
        return False
    if request.get('history','project')=='all':
        return True
    if session.get('remote') or not session.get('cwd'):
        return False
    try:
        project=Path(session['cwd']).expanduser().resolve()
        root=Path(request['project']).expanduser().resolve()
        return project==root or root in project.parents
    except OSError:
        return False
