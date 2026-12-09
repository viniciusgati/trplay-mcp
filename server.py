#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCP stdio - TDS Replay (.trplay / zip do Protheus).

Le o trace uma vez, mantem em memoria e responde consultas compactas:
    action=summary  - resumo do trace
    action=files    - fontes gravadas (com contagem)
    action=at       - variaveis em ARQUIVO:LINHA
    action=var      - historico de uma variavel em ARQUIVO:LINHA
    action=stack    - pilha de chamadas em ARQUIVO:LINHA
    action=grep     - procura texto nos valores gravados

Formato do .trplay: blocos de [4 chars hex = tamanho][gzip]; o texto tem
eventos <pos>, <Push>/<Pop>, <V>/<I>/<AADD>, <OutScope>, <RETURN>.
Sem dependencias externas. Cache em ~/.cache/trplay/.
"""
import bisect
import hashlib
import json
import os
import pickle
import re
import sys
import time
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

SERVER_NAME = "trplay"
SERVER_VER = "1.0.0"
PROTO = "2025-06-18"
PROTO_OK = {"2025-03-26", "2025-06-18", "2025-11-25"}
CACHE_VER = 3
CACHE_DIR = os.path.expanduser("~/.cache/trplay")
TRPLAY_DIR = os.environ.get("TRPLAY_DIR", os.path.expanduser("~/Downloads"))
MAX_CHARS_HARD = 4000

# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------
RE_POS = re.compile(r"^<(\d{2}:\d{2}:\d{2}:\d{3})>-(.+)-(\d+)-(.+)$")
RE_TAG = re.compile(r"^<(V|I|AADD|Push|Pop|RETURN|OutScope|OMI)>(.*)$")
RE_PUSHADDR = re.compile(r"^<Push(0x[0-9A-Fa-f]+)>(.*)$")
RE_VAR = re.compile(r"^(.+?) \(([A-Z][A-Z0-9]*)\) \((\d+)\) = (.*)$", re.S)
RE_VAR_REF = re.compile(r"^(.+?) = (.*)$", re.S)
RE_I = re.compile(
    r"^(.+?) \(([A-Z][A-Z0-9]*)\) \((\d+)\) -> (ARRAY|OBJECT) \((\d+)\) \[(.*?)\]", re.S)
RE_OUTSCOPE = re.compile(r"^(.+?) \(([A-Z][A-Z0-9]*)\) \((\d+)\)$")
RE_MEMBER = re.compile(
    r"^(.+?) \(([A-Z][A-Z0-9]*)\) \((\d+)\)"
    r"(?::([A-Za-z0-9_]+)|\[(.*?)\])"
    r"(?: -> ([A-Z][A-Z0-9]*)(?: \((\d+)\))?(?: \[(.*)\])?)?$", re.S)
RE_MEMBER_NAMED = re.compile(
    r"^(.+?) -> ([A-Z][A-Z0-9]*)(?: \((\d+)\))?(?: \[(.*)\])?$", re.S)

SCOPE = {0: "elem", 1: "public", 2: "private", 3: "static",
         4: "local", 5: "esc5", 6: "SELF", 7: "cb-param"}


def decompress_trplay(path: str) -> bytes:
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:2] == b"PK":
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".trplay")]
            if not names:
                raise ValueError("zip sem arquivo .trplay")
            data = zf.read(names[0])
    off, parts = 0, []
    while off < len(data):
        try:
            size = int(data[off:off + 4].decode("ascii"), 16)
        except Exception:
            raise ValueError("cabecalho invalido no offset %d" % off)
        off += 4
        blob = data[off:off + size]
        if len(blob) != size:
            raise ValueError("bloco truncado no offset %d" % off)
        parts.append(zlib.decompress(blob, 16 + zlib.MAX_WBITS))
        off += size
    return b"".join(parts)


@dataclass(slots=True)
class Value:
    type: str
    scope: int
    raw: str
    kind: str = "V"
    block_type: str = ""
    block_size: int = 0


@dataclass(slots=True)
class Frame:
    id: int
    name: str
    parent: Optional[int]
    caller_file: str = ""
    caller_line: int = 0
    caller_seq: int = 0
    var_events: List[Tuple[int, str, Value]] = field(default_factory=list)
    declared: List[Tuple[str, str, int]] = field(default_factory=list)
    ret: Optional[str] = None


@dataclass(slots=True)
class Hit:
    seq: int
    ts: str
    file: str
    line: int
    frame: int
    refdate: str = ""


class Trace:
    def __init__(self, text: str):
        self.frames: Dict[int, Frame] = {}
        self.hits: Dict[Tuple[str, int], List[Hit]] = {}
        self.order: List[Hit] = []
        self.by_seq = []
        self.seq = 0
        self.cur_file = ""
        self.cur_line = 0
        self.cur_ts = ""
        self.cur_refdate = ""
        self.stack: List[int] = []
        self._last_popped: Optional[int] = None
        self._parse(text)
        self._fix_private_scopes()
        for f in self.frames.values():
            f.var_events.sort(key=lambda e: e[0])
        self._seqs = [h.seq for h in self.order]
        self._frame_hits: Dict[int, List[int]] = {}
        for h in self.order:
            self._frame_hits.setdefault(h.frame, []).append(h.seq)
        self.by_seq = [None] * (self.seq + 1)
        for h in self.order:
            self.by_seq[h.seq] = h

    # ------------------------------------------------------------- parsing
    def _parse(self, text: str):
        pending = None

        def flush():
            nonlocal pending
            if pending is not None:
                k, p = pending
                pending = None
                self._handle(k, p)

        for line in text.split("\r\n"):
            mpos = RE_POS.match(line)
            if mpos:
                flush()
                self._pos(mpos)
                continue
            if line == "":
                flush()
                continue
            mp = RE_PUSHADDR.match(line)
            if mp:
                flush()
                pending = ("Push", (mp.group(2), mp.group(1)))
                continue
            mt = RE_TAG.match(line)
            if mt:
                flush()
                pending = (mt.group(1), mt.group(2))
                continue
            if self._member(line):
                flush()
                continue
            if pending is not None:
                if isinstance(pending[1], tuple):
                    flush()
                    pending = ("RAW", line)
                else:
                    pending = (pending[0], pending[1] + "\n" + line)
            else:
                pending = ("RAW", line)
        flush()

    @staticmethod
    def _member(line: str) -> bool:
        if not line or line[0] in " \t":
            return False
        return bool(RE_MEMBER.match(line) or RE_MEMBER_NAMED.match(line))

    def _pos(self, m):
        ts = sys.intern(m.group(1))
        fname = sys.intern(m.group(2))
        line = int(m.group(3))
        refdate = sys.intern(m.group(4))
        self.cur_ts, self.cur_file, self.cur_line, self.cur_refdate = ts, fname, line, refdate
        self.seq += 1
        self._last_popped = None
        fid = self.stack[-1] if self.stack else -1
        h = Hit(self.seq, ts, fname, line, fid, refdate)
        self.hits.setdefault((fname, line), []).append(h)
        self.order.append(h)

    def _handle(self, kind, payload):
        if kind == "Push":
            name, addr = payload if isinstance(payload, tuple) else (payload.strip(), "")
            self.seq += 1
            self._last_popped = None
            parent = self.stack[-1] if self.stack else None
            f = Frame(len(self.frames), name, parent, self.cur_file,
                      self.cur_line, self.seq)
            self.frames[f.id] = f
            self.stack.append(f.id)
        elif kind == "Pop":
            self.seq += 1
            self._last_popped = self.stack.pop() if self.stack else None
        elif kind == "RETURN":
            self.seq += 1
            self._last_popped = None
            if self.stack:
                self.frames[self.stack[-1]].ret = payload
        elif kind in ("V", "AADD", "I"):
            self.seq += 1
            self._last_popped = None
            if not self.stack:
                return
            v = self._value(kind, payload)
            if v is not None:
                self.frames[self.stack[-1]].var_events.append((self.seq,) + v)
        elif kind == "OutScope":
            m = RE_OUTSCOPE.match(payload.strip())
            if not m:
                return
            target = self._last_popped
            if target is None and self.stack:
                target = self.stack[-1]
            if target is not None:
                self.frames[target].declared.append(
                    (m.group(1), m.group(2), int(m.group(3))))
        elif kind == "RAW":
            self._last_popped = None

    def _value(self, kind, payload):
        if kind == "I":
            m = RE_I.match(payload)
            if not m:
                return None
            return sys.intern(m.group(1)), Value(
                type=sys.intern(m.group(2)), scope=int(m.group(3)),
                raw=m.group(5), kind="I", block_type=sys.intern(m.group(4)),
                block_size=int(m.group(5)))
        m = RE_VAR.match(payload)
        if m:
            return sys.intern(m.group(1)), self._cached(
                sys.intern(m.group(2)), int(m.group(3)), m.group(4), kind)
        m = RE_VAR_REF.match(payload)
        if m:
            return sys.intern(m.group(1)), self._cached("U", 0, m.group(2), kind)
        return None

    @staticmethod
    def _cached(typ, scope, raw, kind):
        if len(raw) <= 24:
            key = (typ, scope, raw, kind)
            v = _VCACHE.get(key)
            if v is not None:
                return v
            v = Value(type=typ, scope=scope, raw=raw, kind=kind)
            if len(_VCACHE) < 300000:
                _VCACHE[key] = v
            return v
        return Value(type=typ, scope=scope, raw=raw, kind=kind)

    def _fix_private_scopes(self):
        for fid in sorted(self.frames):
            f = self.frames[fid]
            keep = []
            for ev in f.var_events:
                if ev[2].scope == 2:
                    cur, alvo = fid, None
                    while cur is not None and cur >= 0:
                        fr = self.frames[cur]
                        if any(n == ev[1] and s == 2 for n, t, s in fr.declared):
                            alvo = cur
                            break
                        cur = fr.parent
                    if alvo is not None and alvo != fid:
                        self.frames[alvo].var_events.append(ev)
                        continue
                keep.append(ev)
            f.var_events = keep

    # --------------------------------------------------------------- query
    def state(self, fid: int, upto: int) -> Dict[str, Value]:
        if fid < 0:
            return {}
        out = {}
        for seq, name, val in self.frames[fid].var_events:
            if seq > upto:
                break
            out[name] = val
        return out

    def between(self, fid: int, a: int, b: int):
        if fid < 0:
            return []
        return [(n, v) for s, n, v in self.frames[fid].var_events if a < s < b]

    def next_seq(self, seq: int, fid: Optional[int] = None) -> int:
        seqs = self._frame_hits.get(fid, []) if fid is not None else self._seqs
        i = bisect.bisect_right(seqs, seq)
        return seqs[i] if i < len(seqs) else 10 ** 18

    def chain(self, fid: int):
        out, cur = [], fid
        while cur is not None and cur >= 0:
            f = self.frames[cur]
            out.append(f)
            cur = f.parent
        return out


# ---------------------------------------------------------------------------
# cache / carga
# ---------------------------------------------------------------------------
_MEM: Dict[str, tuple] = {}
_VCACHE: Dict[tuple, Value] = {}


def resolve_path(path: str) -> str:
    p = os.path.expanduser(path.strip())
    if os.path.isfile(p):
        return os.path.abspath(p)
    for cand in (os.path.join(TRPLAY_DIR, p), p + ".zip", p + ".trplay",
                 os.path.join(TRPLAY_DIR, p + ".zip"),
                 os.path.join(TRPLAY_DIR, p + ".trplay")):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise ValueError("arquivo nao encontrado: %s (TRPLAY_DIR=%s)" % (path, TRPLAY_DIR))


def load(path: str) -> Tuple[Trace, float]:
    abspath = resolve_path(path)
    st = os.stat(abspath)
    key = abspath
    hit = _MEM.get(key)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2], 0.0
    tag = hashlib.sha1(("%s|%s|%s|%s" % (
        abspath, st.st_mtime, st.st_size, CACHE_VER)).encode()).hexdigest()
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, tag + ".pkl")
    t0 = time.perf_counter()
    tr = None
    if os.path.isfile(cache):
        try:
            import gzip
            with gzip.open(cache, "rb") as fh:
                obj = pickle.load(fh)
            if obj.get("v") == CACHE_VER:
                tr = obj["trace"]
        except Exception:
            tr = None
    if tr is None:
        tr = Trace(decompress_trplay(abspath).decode("latin-1"))
        try:
            import gzip
            tmp = cache + ".tmp"
            with gzip.open(tmp, "wb", compresslevel=3) as fh:
                pickle.dump({"v": CACHE_VER, "trace": tr}, fh, protocol=4)
            os.replace(tmp, cache)
        except Exception:
            pass
    dt = time.perf_counter() - t0
    _MEM[key] = (st.st_mtime, st.st_size, tr)
    return tr, dt


# ---------------------------------------------------------------------------
# formatacao (compacta)
# ---------------------------------------------------------------------------
def one_line(s: str) -> str:
    return s.replace("\r", "\\r").replace("\n", "\\n")


def val(v: Value, max_chars: int) -> str:
    if v.kind == "I" and v.block_type:
        return "%s(%d)" % (v.block_type, v.block_size)
    raw = v.raw
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        raw = raw[1:-1].replace('\\"', '"')
    txt = one_line(raw)
    if max_chars and len(txt) > max_chars:
        txt = txt[:max_chars] + "...[%d]" % len(raw)
    # aspas so quando necessario (espaco nas pontas, vazio ou quebra de linha)
    if v.type in ("C", "M") and (txt == "" or txt != txt.strip()
                                 or "\\n" in txt or "\\r" in txt):
        return '"%s"' % txt
    return txt


def vline(name: str, v: Value, max_chars: int) -> str:
    return "%s(%s)=%s" % (name, v.type, val(v, max_chars))


def suggest_file(tr: Trace, want: str) -> str:
    files = sorted({h.file for h in tr.order})
    w = want.upper().replace("\\", "/")
    base = w.split("/")[-1]
    cand = [f for f in files if f.upper().split("/")[-1] == base]
    if not cand:
        cand = [f for f in files if w in f.upper()]
    return ", ".join(cand[:6]) if cand else ""


def find_file(tr: Trace, want: str) -> str:
    files = sorted({h.file for h in tr.order})
    w = want.upper().replace("\\", "/")
    for f in files:
        if f.upper() == w:
            return f
    base = w.split("/")[-1]
    for f in files:
        if f.upper().split("/")[-1] == base:
            return f
    cand = [f for f in files if w in f.upper()]
    if len(cand) == 1:
        return cand[0]
    if cand:
        return cand[0]
    hint = suggest_file(tr, want)
    raise ValueError("fonte nao encontrada: %s%s" % (want, (" (parecido: " + hint + ")") if hint else ""))


def act_summary(tr: Trace, args, dt: float) -> str:
    files = {}
    for h in tr.order:
        files[h.file] = files.get(h.file, 0) + 1
    top = sorted(files.items(), key=lambda kv: -kv[1])[:8]
    out = [
        "events=%d sources=%d frames=%d period=%s..%s src_date=%s load=%.1fs" % (
            len(tr.order), len(files), len(tr.frames),
            tr.order[0].ts, tr.order[-1].ts, tr.order[0].refdate, dt),
        "top: " + ", ".join("%d %s" % (c, f) for f, c in top),
    ]
    return "\n".join(out)


def act_files(tr: Trace, args, dt: float) -> str:
    cnt = {}
    for h in tr.order:
        cnt[h.file] = cnt.get(h.file, 0) + 1
    items = sorted(cnt.items(), key=lambda kv: kv[0].upper())
    q = (args.get("q") or "").upper()
    if q:
        items = [x for x in items if q in x[0].upper()]
    off = max(0, int(args.get("offset") or 0))
    lim = max(1, min(int(args.get("limit") or 50), 500))
    page = items[off:off + lim]
    out = ["sources=%d offset=%d limit=%d" % (len(items), off, lim)]
    out += ["%d %s" % (c, f) for f, c in page]
    if off + len(page) < len(items):
        out.append("(+%d)" % (len(items) - off - len(page)))
    return "\n".join(out)


def _hit_header(i: int, n: int, h: Hit, f: Optional[Frame]) -> str:
    if f is None:
        return "#%d/%d %s %s:%d" % (i, n, h.ts, h.file, h.line)
    return "#%d/%d %s %s:%d fn=%s call=%s:%d" % (
        i, n, h.ts, h.file, h.line, f.name,
        f.caller_file or "?", f.caller_line or 0)


def _print_hit(tr: Trace, h: Hit, args, out: List[str]):
    mc = int(args.get("max_chars") if args.get("max_chars") is not None else 120)
    mc = max(0, min(mc, MAX_CHARS_HARD))
    mode = (args.get("mode") or "touched").lower()
    f = tr.frames.get(h.frame)
    end = tr.next_seq(h.seq, h.frame)
    touched = dict(tr.between(h.frame, h.seq, end))
    if touched:
        out.append("touched:")
        out += [vline(n, v, mc) for n, v in touched.items()]
    if mode in ("state", "both") and f is not None:
        state = tr.state(h.frame, end - 1)
        dmap = {}
        for dn, dtp, ds in f.declared:
            dmap.setdefault(dn, (dtp, ds))
        names = list(dict.fromkeys(list(dmap) + list(state)))
        inc_nil = bool(args.get("include_nil"))
        linhas = []
        for n in names:
            v = state.get(n)
            if v is None:
                if inc_nil:
                    t, s = dmap.get(n, ("?", 0))
                    linhas.append("%s(%s)=NIL" % (n, t))
                continue
            if v.raw == "NIL" and not inc_nil:
                continue
            linhas.append(vline(n, v, mc))
        if linhas:
            out.append("state(%d):" % len(names))
            out += linhas
    if args.get("stack", True):
        ch = tr.chain(h.frame)[:int(args.get("depth") or 8)]
        if ch:
            out.append("stack:")
            for fr in ch:
                nome = fr.name
                if nome.startswith("(CB)"):
                    nome = "(CB)"
                elif len(nome) > 70:
                    nome = nome[:67] + "..."
                out.append("%s @ %s:%d" % (nome, fr.caller_file or "?",
                                           fr.caller_line or 0))


def act_at(tr: Trace, args, dt: float) -> str:
    src = find_file(tr, args.get("file") or "")
    line = int(args.get("line") or 0)
    hits = tr.hits.get((src, line), [])
    if not hits:
        near = sorted({ln for (fn, ln) in tr.hits if fn == src
                       and abs(ln - line) <= 5})
        raise ValueError("sem execucao em %s:%d%s" % (
            src, line, (" (perto: " + ",".join(map(str, near[:8])) + ")") if near else ""))
    lim = max(1, min(int(args.get("limit") or (len(hits) if args.get("all") else 1)), 200))
    if args.get("all"):
        sel = hits[:lim]
        out = ["hits=%d" % len(hits)]
    else:
        idx = max(1, int(args.get("hit") or 1))
        if idx > len(hits):
            raise ValueError("hit %d invalido (hits=%d)" % (idx, len(hits)))
        sel = [hits[idx - 1]]
        out = []
        if len(hits) > 1:
            out.append("hits=%d (hit=%d)" % (len(hits), idx))
    for i, h in enumerate(sel, 1 if not args.get("all") else 1):
        if args.get("all"):
            out.append(_hit_header(i, len(sel), h, tr.frames.get(h.frame)))
        else:
            out.append(_hit_header(sel.index(h) + 1, len(hits), h,
                                   tr.frames.get(h.frame)))
        _print_hit(tr, h, args, out)
    if args.get("all") and len(hits) > len(sel):
        out.append("(+%d hits)" % (len(hits) - len(sel)))
    return "\n".join(out)


def act_var(tr: Trace, args, dt: float) -> str:
    src = find_file(tr, args.get("file") or "")
    line = int(args.get("line") or 0)
    nome = (args.get("name") or "").strip()
    if not nome:
        raise ValueError("informe name")
    hits = tr.hits.get((src, line), [])
    if not hits:
        raise ValueError("sem execucao em %s:%d" % (src, line))
    mc = int(args.get("max_chars") or 160)
    out = ["hits=%d" % len(hits)]
    achou = False
    for i, h in enumerate(hits, 1):
        nxt = tr.next_seq(h.seq, h.frame)
        toc = dict(tr.between(h.frame, h.seq, nxt))
        st = tr.state(h.frame, nxt - 1)
        if nome in toc:
            v, origem = toc[nome], "tocado"
        elif nome in st:
            v, origem = st[nome], "ultimo"
        else:
            continue
        achou = True
        out.append("#%d %s %s(%s)=%s [%s]" % (
            i, h.ts, nome, v.type, val(v, mc), origem))
    if not achou:
        out.append("'%s' nao aparece em %s:%d" % (nome, src, line))
    return "\n".join(out)


def act_stack(tr: Trace, args, dt: float) -> str:
    src = find_file(tr, args.get("file") or "")
    line = int(args.get("line") or 0)
    hits = tr.hits.get((src, line), [])
    if not hits:
        raise ValueError("sem execucao em %s:%d" % (src, line))
    h = hits[max(1, int(args.get("hit") or 1)) - 1]
    ch = tr.chain(h.frame)
    out = ["hits=%d" % len(hits)]
    out += ["%s @ %s:%d" % (f.name, f.caller_file or "?", f.caller_line or 0)
            for f in ch]
    return "\n".join(out)


def act_grep(tr: Trace, args, dt: float) -> str:
    txt = (args.get("text") or "").lower()
    if not txt:
        raise ValueError("informe text")
    lim = max(1, min(int(args.get("limit") or 20), 200))
    mc = int(args.get("max_chars") or 100)
    out, n = [], 0
    for fid in sorted(tr.frames):
        fr = tr.frames[fid]
        seqs = tr._frame_hits.get(fid) or []
        for seq, name, v in fr.var_events:
            if txt not in v.raw.lower():
                continue
            i = bisect.bisect_right(seqs, seq) - 1
            h = tr.by_seq[seqs[i]] if i >= 0 else None
            if h is None:
                continue
            out.append("%s %s:%d %s=%s" % (h.ts, h.file, h.line, name, val(v, mc)))
            n += 1
            if n >= lim:
                break
        if n >= lim:
            break
    return "\n".join(["matches=%d%s" % (n, "+" if n >= lim else "")] + out)


# ---------------------------------------------------------------------------
# MCP
# ---------------------------------------------------------------------------
TOOLS = [{
    "name": "trplay",
    "description": (
        "Consulta trace TDS Replay/Protheus (.trplay ou zip). Resposta compacta. "
        "action: summary|files|at|var|stack|grep. "
        "at/var/stack pedem file (ex.: OFINJD10.PRW) e line; var pede name."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["summary", "files", "at", "var", "stack", "grep"]},
            "path": {"type": "string",
                     "description": "zip/.trplay; nome curto procura em ~/Downloads"},
            "file": {"type": "string", "description": "fonte, ex.: OFINJD10.PRW"},
            "line": {"type": "integer"},
            "name": {"type": "string", "description": "variavel (action=var)"},
            "text": {"type": "string", "description": "busca (action=grep)"},
            "hit": {"type": "integer", "description": "ocorrencia 1..N (default 1)"},
            "all": {"type": "boolean", "description": "todas as ocorrencias"},
            "mode": {"type": "string", "enum": ["touched", "state", "both"],
                     "description": "touched=so as avaliadas (default); state=escopo"},
            "include_nil": {"type": "boolean", "description": "inclui nao avaliadas"},
            "max_chars": {"type": "integer", "description": "truncar valores (default 120)"},
            "limit": {"type": "integer", "description": "max itens (default 20)"},
            "offset": {"type": "integer"},
            "q": {"type": "string", "description": "filtro de fonte (action=files)"},
            "depth": {"type": "integer", "description": "frames da pilha (default 8)"}
        },
        "required": ["action", "path"]
    }
}]

INSTRUCTIONS = (
    "Trace .trplay do Protheus. Fluxo barato: action=summary; depois "
    "action=at com file+line e mode=touched (padrao). Use mode=state para o "
    "escopo completo, var para historico de uma variavel, grep para achar um "
    "valor. Valores longos sao truncados por max_chars.")


def _resp(rid, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, "result": result},
                                ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _err(rid, code, msg):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid,
                                 "error": {"code": code, "message": msg}},
                                ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _call(args):
    action = (args.get("action") or "").strip().lower()
    tr, dt = load(args.get("path") or "")
    fn = {"summary": act_summary, "files": act_files, "at": act_at,
          "var": act_var, "stack": act_stack, "grep": act_grep}.get(action)
    if fn is None:
        raise ValueError("action invalida: %s" % action)
    return fn(tr, args, dt)


def _handle(req):
    method = req.get("method", "")
    rid = req.get("id")
    if rid is None:
        return
    if method == "initialize":
        pv = (req.get("params") or {}).get("protocolVersion")
        _resp(rid, {"protocolVersion": pv if pv in PROTO_OK else PROTO,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VER},
                    "instructions": INSTRUCTIONS})
    elif method == "ping":
        _resp(rid, {})
    elif method == "tools/list":
        _resp(rid, {"tools": TOOLS})
    elif method == "tools/call":
        p = req.get("params") or {}
        if p.get("name") != "trplay":
            return _resp(rid, {"content": [{"type": "text",
                                            "text": "tool desconhecida: %s" % p.get("name")}],
                               "isError": True})
        try:
            out = _call(p.get("arguments") or {})
            _resp(rid, {"content": [{"type": "text", "text": out}]})
        except Exception as e:
            _resp(rid, {"content": [{"type": "text", "text": "ERRO: %s" % e}],
                        "isError": True})
    elif method in ("resources/list", "prompts/list"):
        _resp(rid, {"resources": []} if method == "resources/list" else {"prompts": []})
    else:
        _err(rid, -32601, "metodo nao suportado: %s" % method)


def _cli_main(argv):
    import argparse
    ap = argparse.ArgumentParser(
        prog="trplay-mcp",
        description="Consulta trace .trplay (TDS Replay/Protheus).")
    ap.add_argument("action", choices=["summary", "files", "at", "var",
                                       "stack", "grep"])
    ap.add_argument("path", help=".trplay ou .zip")
    ap.add_argument("file", nargs="?", help="fonte (ex.: OFINJD10.PRW)")
    ap.add_argument("line", nargs="?", type=int)
    ap.add_argument("name", nargs="?", help="variavel (action=var)")
    ap.add_argument("--text", help="busca (action=grep)")
    ap.add_argument("--q", default="", help="filtro de fonte (action=files)")
    ap.add_argument("--hit", type=int, default=1)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--mode", choices=["touched", "state", "both"],
                    default="touched")
    ap.add_argument("--include-nil", action="store_true")
    ap.add_argument("--max-chars", type=int, default=120)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--depth", type=int, default=8)
    ns = ap.parse_args(argv)
    args = vars(ns)
    args["action"] = args.pop("action")
    args["path"] = args.pop("path")
    args["include_nil"] = args.pop("include_nil")
    args["max_chars"] = args.pop("max_chars")
    for k in ("file", "line", "name"):
        if args.get(k) is None:
            args.pop(k, None)
    print(_call(args))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        _cli_main(sys.argv[2:])
        return
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        try:
            _handle(req)
        except Exception as e:
            sys.stderr.write("dispatch: %s\n" % e)


if __name__ == "__main__":
    main()
