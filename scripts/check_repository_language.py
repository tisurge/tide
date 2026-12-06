#!/usr/bin/env python3
"""Keep contributor prose English without banning multilingual product data."""
import ast
import io
import re
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAN = re.compile(r'[\u3400-\u9fff]')
# These documented schema values are persisted compatibility identifiers.
COMPATIBILITY_VALUES = ('继续深挖', '连接新发现', '自由探索')


def violations(root=ROOT):
    problems = []
    documents = [*root.glob('*.md'), *root.glob('docs/*.md'),
                 *root.glob('skills/**/*.md'), *root.glob('evals/*.md')]
    for path in documents:
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if path.relative_to(root).as_posix() == 'skills/tide/references/commands.md':
                for identifier in COMPATIBILITY_VALUES:
                    line = line.replace(identifier, '')
            if HAN.search(line):
                problems.append(f'{path.relative_to(root)}:{number}: translate documentation to English')
    for folder in ('src', 'scripts', 'tests', 'evals', 'skills'):
        for path in (root/folder).rglob('*.py'):
            source = path.read_text(encoding='utf-8')
            for token in tokenize.generate_tokens(io.StringIO(source).readline):
                if token.type == tokenize.COMMENT and HAN.search(token.string):
                    problems.append(f'{path.relative_to(root)}:{token.start[0]}: translate comment to English')
            for node in ast.walk(ast.parse(source)):
                if folder == 'src' and isinstance(node, ast.Raise):
                    if any(isinstance(value, ast.Constant) and isinstance(value.value, str)
                           and HAN.search(value.value) for value in ast.walk(node)):
                        problems.append(f'{path.relative_to(root)}:{node.lineno}: use an English diagnostic and localize at presentation')
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    if HAN.search(ast.get_docstring(node) or ''):
                        problems.append(f'{path.relative_to(root)}:{getattr(node, "lineno", 1)}: translate docstring to English')
    for path in (root/'src/tide/web/static').glob('*.js'):
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if line.lstrip().startswith('//') and HAN.search(line):
                problems.append(f'{path.relative_to(root)}:{number}: translate comment to English')
    return problems


if __name__ == '__main__':
    problems = violations()
    print('\n'.join(problems) if problems else 'Contributor documentation, comments and docstrings use English.')
    raise SystemExit(bool(problems))
