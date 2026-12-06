#!/usr/bin/env python3
"""Enforce internal source acyclicity and unidirectional package layering."""
import ast
from pathlib import Path

ALLOWED_PACKAGE_DEPS = {
    'core': frozenset(),
    'sessions': frozenset(('core',)),
    'sources': frozenset(('core',)),
    'recommendation': frozenset(('core', 'sessions', 'sources')),
    'todos': frozenset(('core', 'sessions', 'sources', 'recommendation')),
    'feed': frozenset(('core', 'sessions', 'sources', 'recommendation', 'todos')),
    'app': frozenset(('core', 'sessions', 'sources', 'recommendation', 'todos', 'feed')),
    'web': frozenset(('core', 'sessions', 'sources', 'app')),
}


def _module_name(root, path):
    parts = path.relative_to(root).with_suffix('').parts
    if parts and parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def _import_graph(root):
    modules = {}
    for path in root.rglob('*.py'):
        name = _module_name(root, path)
        if name:
            modules[name] = path
    edges = {key: set() for key in modules}
    for name, path in modules.items():
        pkg_parts = name.split('.') if path.name == '__init__.py' else name.split('.')[:-1]
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    base = pkg_parts[:len(pkg_parts) - (node.level - 1)]
                    target = '.'.join(base + ([node.module] if node.module else []))
                else:
                    target = node.module or ''
                if target in modules:
                    edges[name].add(target)
                for alias in node.names:
                    sub = f'{target}.{alias.name}' if target else alias.name
                    if sub in modules:
                        edges[name].add(sub)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in modules:
                        edges[name].add(alias.name)
    return modules, edges


def import_cycles(root):
    _, edges = _import_graph(root)
    stack = []
    indices = {}
    low = {}
    active = set()
    cycles = []

    def visit(name):
        indices[name] = low[name] = len(indices)
        stack.append(name)
        active.add(name)
        for target in edges[name]:
            if target not in indices:
                visit(target)
                low[name] = min(low[name], low[target])
            elif target in active:
                low[name] = min(low[name], indices[target])
        if low[name] == indices[name]:
            group = []
            while True:
                target = stack.pop()
                active.remove(target)
                group.append(target)
                if target == name:
                    break
            if len(group) > 1:
                cycles.append(sorted(group))

    for name in edges:
        if name not in indices:
            visit(name)
    return cycles


def _package_of(module):
    parts = module.split('.')
    if len(parts) >= 2 and parts[0] == 'tide' and parts[1] in ALLOWED_PACKAGE_DEPS:
        return parts[1]
    return None


def layer_violations(root):
    _, edges = _import_graph(root)
    violations = []
    for source, targets in sorted(edges.items()):
        src_pkg = _package_of(source)
        if src_pkg is None:
            continue
        allowed = ALLOWED_PACKAGE_DEPS[src_pkg]
        for target in sorted(targets):
            dst_pkg = _package_of(target)
            if dst_pkg is None or dst_pkg == src_pkg:
                continue
            if dst_pkg not in allowed:
                violations.append((source, src_pkg, target, dst_pkg))
    return violations


if __name__ == '__main__':
    src_root = Path(__file__).resolve().parents[1] / 'src'
    cycles = import_cycles(src_root)
    violations = layer_violations(src_root)
    for group in cycles:
        print('Import cycle: ' + ', '.join(group))
    for source, src_pkg, target, dst_pkg in violations:
        print(f'Layer violation: {source} ({src_pkg}) -> {target} ({dst_pkg})')
    if not cycles and not violations:
        print('No internal source import cycles or package layer violations.')
    raise SystemExit(bool(cycles or violations))
