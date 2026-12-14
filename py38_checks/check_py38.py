#!/usr/bin/env python3
"""Flag syntax newer than Python 3.8 (match, X|Y types, parenthesized with, etc).
Works on any Python >= 3.8:   python check_py38.py *.py
Also run fix_py38_fstrings.py for the 3.12 f-string case, which ast can't see."""
import ast, sys
bad = 0
for p in sys.argv[1:]:
    try:
        ast.parse(open(p, encoding='utf-8').read(), p, feature_version=(3, 8))
    except SyntaxError as e:
        bad += 1
        print('{}:{}: {}'.format(p, e.lineno, e.msg))
print('OK' if not bad else '{} file(s) with problems'.format(bad))
sys.exit(bool(bad))
