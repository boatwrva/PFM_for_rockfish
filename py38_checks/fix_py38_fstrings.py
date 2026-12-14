#!/usr/bin/env python3
"""
Find (and optionally fix) f-strings that only work on Python 3.12+ (PEP 701):

  1. f-strings that reuse their own quote character inside {...}
        f'{d['k']}'        ->  f'{d["k"]}'   (or outer quotes swapped)
  2. f-strings with a backslash inside {...}
        f"{'\\n'}"          ->  f"\\n"        (simple literal-only fields)
        f"{'\\n'.join(x)}"  ->  can't be auto-fixed; reported for hand editing

Run this on your LOCAL machine (needs Python 3.12+ to tokenize such code):

    python fix_py38_fstrings.py file.py            # report only
    python fix_py38_fstrings.py file.py --fix      # rewrite in place

On Expanse (3.8), verify with:  python -m py_compile file.py
"""
import sys, io, tokenize

if sys.version_info < (3, 12):
    sys.exit("Run this with Python 3.12+ (it needs the PEP 701 tokenizer).")


def tokens(src):
    return list(tokenize.generate_tokens(io.StringIO(src).readline))


def offsets(src):
    starts, n = [], 0
    for l in src.splitlines(keepends=True):
        starts.append(n); n += len(l)
    return lambda pos: starts[pos[0] - 1] + pos[1]


# ---------------------------------------------------------------- pass 1: quotes
def scan_quotes(src):
    bad, stack = [], []
    for t in tokens(src):
        if t.type == tokenize.FSTRING_START:
            q = t.string[-3:] if t.string[-3:] in ('"""', "'''") else t.string[-1]
            stack.append(dict(start=t.start, quote=q, offending=False, depth=0,
                              nested=[], has_nested_f=False))
        elif t.type == tokenize.FSTRING_END:
            f = stack.pop()
            if f['offending'] and not stack:
                bad.append((f['start'], t.end, f['quote'], f['nested'], f['has_nested_f']))
            elif f['offending']:
                stack[-1]['offending'] = True
                stack[-1]['has_nested_f'] = True
        elif stack:
            if t.type == tokenize.OP and t.string == '{':
                stack[-1]['depth'] += 1
            elif t.type == tokenize.OP and t.string == '}':
                stack[-1]['depth'] -= 1
            elif t.type in (tokenize.STRING, tokenize.FSTRING_START) and stack[-1]['depth'] > 0:
                if t.string.lstrip('rRbBfFuU')[:1] == stack[-1]['quote'][:1]:
                    stack[-1]['offending'] = True
                    if t.type == tokenize.STRING:
                        stack[-1]['nested'].append((t.start, t.end))
                    else:
                        stack[-1]['has_nested_f'] = True
    return bad


def fix_quotes(src):
    off = offsets(src)
    out, last, unfixed = [], 0, []
    for (s, e, q, nested, has_nf) in scan_quotes(src):
        a, b = off(s), off(e)
        seg = src[a:b]
        pl = seg.index(q[0])
        body = seg[pl + len(q): -len(q)]
        other = '"' if q[0] == "'" else "'"
        print(f"  [quotes]    line {s[0]}: {seg.strip()[:90]}")
        new = None
        if len(q) == 1 and other not in body:
            new = seg[:pl] + other + body + other
        elif len(q) == 1 and nested and not has_nf:
            reps, ok = [], True
            for (ns, ne) in nested:
                na, nb = off(ns) - a, off(ne) - a
                lit = seg[na:nb]; inner = lit[1:-1]
                if lit[0] != q[0] or other in inner or '\\' in inner:
                    ok = False; break
                reps.append((na, nb, other + inner + other))
            if ok:
                new = seg
                for na, nb, rep in sorted(reps, reverse=True):
                    new = new[:na] + rep + new[nb:]
        if new is None:
            unfixed.append(s[0]); continue
        out.append(src[last:a]); out.append(new); last = b
    out.append(src[last:])
    return ''.join(out), unfixed


# ------------------------------------------------------------- pass 2: backslashes
def fix_backslashes(src):
    toks = tokens(src)
    off = offsets(src)
    stack, hits = [], []          # hits: (i_of_string_token, fstring_quote)
    for i, t in enumerate(toks):
        if t.type == tokenize.FSTRING_START:
            q = t.string[-3:] if t.string[-3:] in ('"""', "'''") else t.string[-1]
            stack.append(dict(q=q, depth=0, raw='r' in t.string.lower()))
        elif t.type == tokenize.FSTRING_END:
            stack.pop()
        elif stack:
            f = stack[-1]
            if t.type == tokenize.OP and t.string == '{':
                f['depth'] += 1
            elif t.type == tokenize.OP and t.string == '}':
                f['depth'] -= 1
            elif f['depth'] > 0 and t.type in (tokenize.STRING, tokenize.OP) and '\\' in t.string:
                hits.append((i, f['q']))
            elif f['depth'] > 0 and t.type == tokenize.STRING and '\\' in t.string:
                hits.append((i, f['q']))
    out, last, unfixed, done = [], 0, [], set()
    for (i, q) in hits:
        t = toks[i]
        if i in done:
            continue
        simple = (t.type == tokenize.STRING and toks[i-1].string == '{' and toks[i+1].string == '}'
                  and t.string[0] in '"\'' and t.string[0] != '"""'[:1] * 0 and len(q) == 1)
        lit = t.string
        inner = lit[1:-1] if lit[:3] not in ('"""', "'''") else None
        if simple and inner is not None and q not in inner and '{' not in inner and '}' not in inner:
            a, b = off(toks[i-1].start), off(toks[i+1].end)
            print(f"  [backslash] line {t.start[0]}: {src[a:b]}  ->  {inner}")
            out.append(src[last:a]); out.append(inner); last = b
        else:
            print(f"  [backslash] line {t.start[0]}: needs hand edit (move the backslash "
                  f"string into a variable before the f-string)")
            unfixed.append(t.start[0])
    out.append(src[last:])
    return ''.join(out), unfixed


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    path, fix = sys.argv[1], '--fix' in sys.argv
    src = open(path, encoding='utf-8').read()
    s1, un1 = fix_quotes(src)
    s2, un2 = fix_backslashes(s1)
    if s2 == src and not un1 and not un2:
        print("No 3.12-only f-strings found.")
        return
    if fix:
        open(path, 'w', encoding='utf-8').write(s2)
        print(f"\nRewrote {path}." if s2 != src else "\nNothing could be auto-fixed.")
    else:
        print("\nRe-run with --fix to apply.")
    if un1 or un2:
        print("Needs manual edit on lines:", sorted(set(un1 + un2)))

main()
