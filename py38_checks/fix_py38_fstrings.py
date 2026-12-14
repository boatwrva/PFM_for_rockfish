#!/usr/bin/env python3
"""
Find (and optionally fix) f-strings that only work on Python 3.12+ (PEP 701),
i.e. f-strings that reuse their own quote character inside {...}.

Run this on your LOCAL machine (needs Python 3.12+ to tokenize such code):

    python fix_py38_fstrings.py util_functions.py            # report only
    python fix_py38_fstrings.py util_functions.py --fix      # rewrite in place

The fix swaps the outer quotes when the f-string contains none of the other quote type;
otherwise it switches just the offending inner strings (e.g. PFM['x'] -> PFM["x"]). Anything it can't fix safely is reported for hand editing.

On Expanse (3.8), verify with:  python -m py_compile util_functions.py
"""
import sys, io, tokenize

if sys.version_info < (3, 12):
    sys.exit("Run this with Python 3.12+ (it needs the PEP 701 tokenizer).")

def scan(src):
    """Return list of (start, end, problem) for outermost offending f-strings,
    as ((row, col), (row, col))."""
    toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    bad, stack = [], []   # stack of dicts per open f-string
    for t in toks:
        if t.type == tokenize.FSTRING_START:
            q = t.string[-1] if t.string[-3:] not in ('"""', "'''") else t.string[-3:]
            stack.append(dict(start=t.start, quote=q, offending=False, depth=0, nested=[], has_nested_f=False))
        elif t.type == tokenize.FSTRING_END:
            f = stack.pop()
            if f['offending'] and not stack:        # outermost only
                bad.append((f['start'], t.end, f['quote'], f['nested'], f['has_nested_f']))
            elif f['offending'] and stack:
                stack[-1]['offending'] = True       # bubble up
                stack[-1]['has_nested_f'] = True
        elif stack:
            if t.type == tokenize.OP and t.string == '{':
                stack[-1]['depth'] += 1
            elif t.type == tokenize.OP and t.string == '}':
                stack[-1]['depth'] -= 1
            elif t.type in (tokenize.STRING, tokenize.FSTRING_START) and stack[-1]['depth'] > 0:
                s = t.string
                if s.lstrip('rRbBfFuU')[:1] == stack[-1]['quote'][:1]:
                    stack[-1]['offending'] = True
                    if t.type == tokenize.STRING:
                        stack[-1]['nested'].append((t.start, t.end))
                    else:
                        stack[-1]['has_nested_f'] = True
    return bad

def to_offsets(src, pos):
    lines = src.splitlines(keepends=True)
    row, col = pos
    return sum(len(l) for l in lines[:row-1]) + col

def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    path, fix = sys.argv[1], '--fix' in sys.argv
    src = open(path, encoding='utf-8').read()
    bad = scan(src)
    if not bad:
        print("No 3.12-only f-strings found.")
        return
    out, last, unfixed = [], 0, []
    for (s, e, q, nested, has_nf) in bad:
        a, b = to_offsets(src, s), to_offsets(src, e)
        seg = src[a:b]
        prefix_len = seg.index(q[0])
        body = seg[prefix_len + len(q): -len(q)]
        other = '"' if q[0] == "'" else "'"
        print(f"line {s[0]}: {seg.strip()[:100]}")
        if len(q) == 1 and other not in body:
            # Option A: swap the outer quotes
            new = seg[:prefix_len] + other + body + other
        elif len(q) == 1 and nested and not has_nf:
            # Option B: keep outer quotes, switch the offending inner strings
            new, ok, cur = seg, True, []
            for (ns, ne) in nested:
                na, nb = to_offsets(src, ns) - a, to_offsets(src, ne) - a
                lit = seg[na:nb]
                inner = lit[1:-1]
                if lit[0] != q[0] or other in inner or '\\' in inner:
                    ok = False; break
                cur.append((na, nb, other + inner + other))
            if ok:
                new = seg
                for na, nb, rep in sorted(cur, reverse=True):
                    new = new[:na] + rep + new[nb:]
            else:
                unfixed.append(s[0]); continue
        else:
            unfixed.append(s[0]); continue
        out.append(src[last:a]); out.append(new); last = b
    out.append(src[last:])
    if fix:
        open(path, 'w', encoding='utf-8').write(''.join(out))
        print(f"\nFixed {len(bad) - len(unfixed)} f-string(s) in {path}.")
    else:
        print(f"\n{len(bad)} offending f-string(s). Re-run with --fix to rewrite.")
    if unfixed:
        print("Needs manual edit (uses both quote types):", unfixed)

main()
