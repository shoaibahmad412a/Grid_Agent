"""Rule-based baseline (Step 9): a keyword and regex parser in place of the LLM.

It answers the same question as the LLM in Modes 2-4: operator text ->
edits in the schema. It is plugged in as a backend ("rules"), so it goes
through exactly the same checker, solver, verifier and grading. In Modes
3-4, when the checker rejects its edits, it does not retry: it refuses and
passes the checker's message on as the reason. It cannot set a dispatch, so
it has no Mode 1.

The rules were written from the edit schema and general control-room
phrasing, tested on generic phrases (tests/test_step9.py), and not tuned on
benchmark results: the pilot misses (e.g. "75% of its 271 MW maximum",
"stay at 80 MW or more") were left as they are. The 30-bus requests had been
read during earlier work, so the clean test of the rules is the 118-bus
benchmark, whose text is written after them. They are deliberately simple;
the point is to show what plain pattern matching achieves without an LLM.

What it understands
- Branches: "L12", "line 12", or two end buses next to a branch word
  ("the line between bus 5 and bus 7", "transformer 28-27"). If two
  branches join the same buses, the request is ambiguous and it refuses.
- Generators: "G3", or "the unit/generator at bus 5" (the producing unit
  at that bus if there are several).
- Loads: "bus 7" with a load word, or any bus in a sentence with a load change.
- Actions, read from the words after each item (or, if none, before it,
  or shared with the next item of the same kind: "bus 1 and bus 6 up 10%"):
  out / back in service; line rating in MW or %; generator max / min in MW
  or % of its maximum, "run at X MW" (fixed output); cost change by %,
  "x1.5", double, half; load "to X MW", "by X MW", "+/- X %", double,
  half, disconnected.
"""
from __future__ import annotations

import json
import re

from src.llm import LLM, _meta
from src.network import Network

NUM = r"(\d+(?:\.\d+)?)"
BRANCH_WORDS = r"(?:line|lines|branch|branches|circuit|circuits|transformer|transformers|tie|feeder|link|corridor|xfmr)"
OUT_WORDS = r"\b(?:out|trip|trips|tripped|tripping|open|opened|outage|fault|faulted|lost|loss|down|offline|off-line|" \
            r"de-?energi[sz]ed|disconnect\w*|remove\w*|maintenance|isolat\w*|fail\w*|damage\w*|unavailable|shut\s*down|" \
            r"forced|switched\s*off|taken\s*off|withdrawn)\b"
IN_WORDS = r"\b(?:back\s+in(?:to)?\s+service|restored|returned|return\w*\s+to\s+service|back\s+online|reclosed|" \
           r"re-?energi[sz]ed|in\s+service\s+again|put\s+back|reconnected|brought\s+back)\b"
UP_WORDS = r"\b(?:up|rise|rises|rising|rose|raise\w*|increase\w*|higher|more|grow\w*|jump\w*|add\w*|extra|additional|" \
           r"plus|climb\w*|spike\w*|expensive|surge\w*)\b|\+"
DOWN_WORDS = r"\b(?:down|drop\w*|fall\w*|fell|decrease\w*|reduce\w*|reduction|lower\w*|less|cut\w*|cheaper|decline\w*|" \
             r"discount\w*|minus|shed\w*)\b"
COST_WORDS = r"\b(?:cost\w*|price\w*|fuel|expensive|cheap\w*|bid\w*|tariff\w*|contract\w*|\$/mwh|marginal)\b"
MIN_WORDS = r"\b(?:minimum|min|at\s+least|must[\s-]*run|pmin|floor|no\s+less\s+than|not\s+below)\b"
MAX_WORDS = r"\b(?:limit\w*|cap\w*|max\w*|derat\w*|restrict\w*|pmax|no\s+more\s+than|at\s+most|not\s+above|" \
            r"up\s+to|reduce\w*|curtail\w*|only)\b"
RATING_WORDS = r"\b(?:rating|rated|derat\w*|limit\w*|capacity|thermal|ampacity|uprat\w*|re-?rat\w*)\b"
LOAD_WORDS = r"\b(?:load|loads|demand|consumption|customer\w*|feeder\s+load|draw\w*)\b"
ZERO_WORDS = r"\b(?:disconnect\w*|shed|zero|cut\s+off|switched\s+off|dropped|lost|offline|tripped|out)\b|\b0\s*mw\b"
UNSUPPORTED = r"\b(?:voltage|reactive|mvar|frequency|tap|angle|kv|power\s+factor|var)\b"


def _factor_words(t: str) -> float | None:
    if re.search(r"\b(?:double\w*|twice|two\s+times)\b", t):
        return 2.0
    if re.search(r"\b(?:triple\w*|three\s+times|threefold)\b", t):
        return 3.0
    if re.search(r"\b(?:half|halve\w*|50\s*%\s+of)\b", t):
        return 0.5
    m = re.search(r"(?:\bx\s*|×\s*|\*\s*)" + NUM + r"\b|" + NUM + r"\s*(?:x|×|times)\b", t)
    if m:
        return float(m.group(1) or m.group(2))
    return None


def _pct(t: str):
    """('to'|'by'|None, value) of the first percentage in t, or None."""
    m = re.search(r"(to|by|of)?\s*([+-])?\s*" + NUM + r"\s*(?:%|percent|per\s*cent)", t)
    if not m:
        return None
    sign = -1 if m.group(2) == "-" else 1
    return (m.group(1), sign * float(m.group(3)))


def _direction(t: str) -> int:
    """+1 up, -1 down, 0 unknown."""
    d = re.search(DOWN_WORDS, t)
    u = re.search(UP_WORDS, t)
    if d and (not u or d.start() < u.start()):
        return -1
    return 1 if u else 0


def _mw(t: str) -> float | None:
    m = re.search(NUM + r"\s*mw\b", t)
    return float(m.group(1)) if m else None


class RuleParser:
    """Operator text -> {"edits": [...], "refuse": bool, "reason": str} for one network."""

    def __init__(self, net: Network):
        self.net = net
        self.pairs: dict[frozenset, list[str]] = {}
        for k, lid in enumerate(net.line_ids):
            self.pairs.setdefault(frozenset((int(net.br_from[k]), int(net.br_to[k]))), []).append(lid)

    # ---- items -----------------------------------------------------------
    def _items(self, s: str) -> list[tuple[int, int, str, object]]:
        """(start, end, kind, value) for branches, generators and buses in one sentence (lower case)."""
        found, taken = [], []

        def free(a, b):
            return all(b <= x or a >= y for x, y in taken)

        def add(a, b, kind, val):
            if free(a, b):
                found.append((a, b, kind, val))
                taken.append((a, b))

        # branches by two end buses, with a branch word within 40 characters
        for m in re.finditer(r"(?:between\s+)?(?:bus(?:es)?\s*)?(\d+)\s*(?:-|–|—|to|and|&|/)\s*(?:bus\s*)?(\d+)\b", s):
            a, b = int(m.group(1)), int(m.group(2))
            near = s[max(0, m.start() - 40): m.end() + 40]
            if a != b and re.search(BRANCH_WORDS, near) and not re.search(r"\b[lg]\s*\d", s[m.start():m.end()]):
                ids = self.pairs.get(frozenset((a, b)))
                if ids:
                    add(m.start(), m.end(), "line", ids if len(ids) > 1 else ids[0])
        for m in re.finditer(r"\bl\s*-?\s*(\d+)\b", s):
            add(m.start(), m.end(), "line", f"L{int(m.group(1))}")
        for m in re.finditer(r"\b(?:line|branch|circuit)\s+(?:no\.?\s*|number\s*|#\s*)?(\d+)\b(?!\s*(?:-|–|to|and)\s*\d)", s):
            add(m.start(), m.end(), "line", f"L{int(m.group(1))}")
        # generators
        for m in re.finditer(r"\bg\s*-?\s*(\d+)\b", s):
            add(m.start(), m.end(), "gen", f"G{int(m.group(1))}")
        unit = r"(?:unit|generator|gen|plant|machine|generation|station)"
        for m in re.finditer(unit + r"\s+(?:at|on|of|connected\s+to)\s+bus\s*(\d+)|\bbus\s*(\d+)\s*(?:'s)?\s*" + unit, s):
            g = self._gen_at(int(m.group(1) or m.group(2)))
            if g:
                add(m.start(), m.end(), "gen", g)
        # buses
        for m in re.finditer(r"\bbus(?:es)?\s*(?:no\.?\s*)?(\d+)\b", s):
            add(m.start(), m.end(), "bus", int(m.group(1)))
        # "buses 12 and 14": the second number
        for m in re.finditer(r"\bbus(?:es)?\s*\d+\s*(?:,|and|&)\s*(\d+)\b", s):
            add(m.start(1), m.end(1), "bus", int(m.group(1)))
        return sorted(found)

    def _gen_at(self, bus: int) -> str | None:
        at = [k for k in range(self.net.n_gen) if int(self.net.gen_bus[k]) == bus]
        if not at:
            return None
        producing = [k for k in at if self.net.pmax_file[k] > 0]
        return self.net.gen_ids[(producing or at)[0]]

    # ---- actions ---------------------------------------------------------
    def _line_action(self, lid, t):
        if re.search(IN_WORDS, t):
            return [{"action": "set_line_status", "line": lid, "status": "in"}]
        if re.search(RATING_WORDS, t) or (re.search(r"\b(?:to|at)\s+\d", t) and _mw(t) is not None):
            mw, pct = _mw(t), _pct(t)
            if mw is not None:
                return [{"action": "set_line_rating", "line": lid, "rate_mw": mw}]
            if pct and self._known_line(lid):
                rate = float(self.net.rate_a[self.net.line_index(lid)])
                f = pct[1] / 100 if pct[0] in ("to", "of", None) and pct[1] < 100 and not re.search(DOWN_WORDS, t) \
                    else 1 + _direction(t) * pct[1] / 100
                return [{"action": "set_line_rating", "line": lid, "rate_mw": round(rate * f, 4)}]
        if re.search(OUT_WORDS, t):
            return [{"action": "set_line_status", "line": lid, "status": "out"}]
        return None

    def _known_line(self, lid):
        try:
            self.net.line_index(lid)
            return True
        except KeyError:
            return False

    def _gen_pmax(self, gid):
        try:
            return float(self.net.pmax_file[self.net.gen_index(gid)])
        except KeyError:
            return None

    def _gen_action(self, gid, t):
        if re.search(IN_WORDS, t):
            return [{"action": "set_gen_status", "gen": gid, "status": "in"}]
        if re.search(COST_WORDS, t):
            f = _factor_words(t)
            if f is None:
                pct = _pct(t)
                if pct:
                    d = _direction(t) or 1
                    f = 1 + d * abs(pct[1]) / 100 if pct[0] != "to" else pct[1] / 100
            if f is not None:
                return [{"action": "scale_cost", "gen": gid, "factor": round(f, 6)}]
        mw, pct = _mw(t), _pct(t)
        fixed = re.search(r"\b(?:run|operate|dispatch|set|hold|keep)\w*\b.*\bat\s+" + NUM + r"\s*mw", t)
        if fixed:
            v = float(fixed.group(1))
            return [{"action": "set_gen_limits", "gen": gid, "pmax_mw": v, "pmin_mw": v}]
        lims = []
        mins = re.search(MIN_WORDS + r"[^.;]*?" + NUM + r"\s*mw", t)
        if mins:
            lims.append(("pmin_mw", float(mins.group(1))))
        if mw is not None or pct:
            if re.search(MAX_WORDS, t) or (pct and not re.search(OUT_WORDS, t)):
                mx = re.search(MAX_WORDS + r"[^.;]*?" + NUM + r"\s*mw", t)
                if mx and not (mins and mx.group(1) == mins.group(1)):
                    lims.append(("pmax_mw", float(mx.group(1))))
                elif pct and self._gen_pmax(gid) is not None:
                    p = self._gen_pmax(gid)
                    f = pct[1] / 100 if pct[0] in ("to", "of", None) and not re.search(r"\bby\b", t) \
                        else 1 - abs(pct[1]) / 100
                    lims.append(("pmax_mw", round(p * f, 4)))
                elif mw is not None and not mins:
                    lims.append(("pmax_mw", mw))
        if lims:
            e = {"action": "set_gen_limits", "gen": gid, "pmax_mw": None, "pmin_mw": None}
            e.update(dict(lims))
            return [e]
        if re.search(OUT_WORDS, t):
            return [{"action": "set_gen_status", "gen": gid, "status": "out"}]
        return None

    def _load_action(self, bus, t):
        if not (re.search(LOAD_WORDS, t) or _pct(t) or _mw(t) is not None or _factor_words(t)):
            return None
        try:
            pd0 = float(self.net.pd[self.net.bus_index(bus)])
        except KeyError:
            pd0 = None
        if re.search(ZERO_WORDS, t) and _pct(t) is None and not re.search(r"\b(?:by|to)\s+\d", t):
            return [{"action": "set_load", "bus": bus, "pd_mw": 0.0}]
        f = _factor_words(t)
        if f is not None:
            return [{"action": "scale_load", "bus": bus, "factor": f}]
        m_abs = re.search(r"\b(?:to|at|now|is|becomes|=|of|reaches|reached|at\s+about)\s*" + NUM + r"\s*mw", t)
        m_rel = re.search(r"\b(?:by|another|additional|extra|plus)\s*" + NUM + r"\s*mw|" + NUM +
                          r"\s*mw\s+(?:more|higher|extra|additional|less|lower|up|down)|[+]\s*" + NUM + r"\s*mw", t)
        if m_rel and pd0 is not None:
            v = float(next(g for g in m_rel.groups() if g))
            d = _direction(t) or 1
            return [{"action": "set_load", "bus": bus, "pd_mw": round(pd0 + d * v, 4)}]
        if m_abs:
            return [{"action": "set_load", "bus": bus, "pd_mw": float(m_abs.group(1))}]
        pct = _pct(t)
        if pct:
            if pct[0] == "to" and not re.search(UP_WORDS + "|" + DOWN_WORDS, t):
                return [{"action": "scale_load", "bus": bus, "factor": pct[1] / 100}]
            d = -1 if pct[1] < 0 else (_direction(t) or 1)
            return [{"action": "scale_load", "bus": bus, "factor": round(1 + d * abs(pct[1]) / 100, 6)}]
        mw = _mw(t)
        if mw is not None:
            return [{"action": "set_load", "bus": bus, "pd_mw": mw}]
        return None

    # ---- whole request -----------------------------------------------------
    def parse(self, text: str) -> dict:
        edits, ambiguous = [], []
        sentences = [x for x in re.split(r"(?<!\d)[.;!?](?!\d)|\n", text.lower()) if x.strip()]
        for s in sentences:
            items = self._items(s)
            acts = []
            for i, (a, b, kind, val) in enumerate(items):
                nxt = items[i + 1][0] if i + 1 < len(items) else len(s)
                prv = items[i - 1][1] if i > 0 else 0
                after, before = s[b:nxt], s[prv:a]
                fn = {"line": self._line_action, "gen": self._gen_action, "bus": self._load_action}[kind]
                if isinstance(val, list):              # parallel branches: cannot tell which one
                    ambiguous.append(val)
                    acts.append(None)
                    continue
                if i == 0:      # the words before the first item belong to it ("Limit G4 to ...")
                    acts.append(fn(val, before + " " + after))
                else:
                    acts.append(fn(val, after) or fn(val, before))
            # an item without its own action shares the next (or previous) same-kind item's action
            for i, (a, b, kind, val) in enumerate(items):
                if acts[i] is not None or isinstance(val, list):
                    continue
                for j in list(range(i + 1, len(items))) + list(range(i - 1, -1, -1)):
                    if items[j][2] == kind and acts[j]:
                        acts[i] = [{**e, **({"line": val} if kind == "line" else {"gen": val} if kind == "gen"
                                            else {"bus": val})} for e in acts[j]]
                        break
            for x in acts:
                for e in x or []:
                    if e not in edits:
                        edits.append(e)
        if ambiguous:
            return {"edits": [], "refuse": True,
                    "reason": f"Ambiguous branch: {' or '.join(ambiguous[0])} join the same buses."}
        if not edits:
            if re.search(UNSUPPORTED, text.lower()):
                return {"edits": [], "refuse": True, "reason": "This request is outside the DC model (no edit fits)."}
            return {"edits": [], "refuse": True, "reason": "No grid change could be recognised in the request."}
        return {"edits": edits, "refuse": False, "reason": ""}


class RuleLLM(LLM):
    """Backend 'rules': answers with RuleParser instead of a language model (no tokens, no cost)."""
    name = "rules"
    model = "rule-parser-v1"

    def __init__(self, net: Network):
        self.parser = RuleParser(net)

    def complete(self, messages, request_id=None):
        import time
        t0 = time.perf_counter()
        last = messages[-1]["content"] if messages else ""
        if messages and messages[-1]["role"] == "user" and last.startswith("Your edits were rejected:"):
            reason = last[len("Your edits were rejected:"):].split(" Fix them")[0].strip()
            out = {"edits": [], "refuse": True, "reason": reason}
        else:
            user = [m["content"] for m in messages if m["role"] == "user"]
            out = self.parser.parse(user[0] if user else "")
        return json.dumps(out), _meta(self.model, time.perf_counter() - t0, 0, 0, note="rule-based baseline")
