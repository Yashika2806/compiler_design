"""Phase 5: improve the three-address code from Phase 4, one change at a time."""

import math
import re
from collections import Counter

from .tac_gen import TACGenerator

NUM = re.compile(r"^-?\d+(\.\d+)?[fFlLuU]*$")
TEMP = re.compile(r"^t\d+$")


def is_num(s):
    return s is not None and NUM.match(str(s)) is not None


def num(s):
    s = re.sub(r"[fFlLuU]+$", "", str(s))
    return float(s) if "." in s else int(s)


def fold_value(op, a, b):
    x, y = num(a), num(b)
    isf = isinstance(x, float) or isinstance(y, float)
    if op == "+":  r = x + y
    elif op == "-": r = x - y
    elif op == "*": r = x * y
    elif op == "/":
        if y == 0: return None
        r = x / y if isf else int(x / y)
    elif op == "%":
        if y == 0 or isf: return None
        r = int(math.fmod(x, y))
    elif op == "<":  r = int(x < y)
    elif op == ">":  r = int(x > y)
    elif op == "<=": r = int(x <= y)
    elif op == ">=": r = int(x >= y)
    elif op == "==": r = int(x == y)
    elif op == "!=": r = int(x != y)
    else:
        return None
    return str(r)


def reads_of(code):
    """How many times each name is READ. Array reads/writes and alloc sizes count as reads too,
    so the index calculations they need are never thrown away as 'unused'."""
    c = Counter()
    for ins in code:
        op = ins["op"]
        if op in ("binop", "aload", "astore"):
            c[ins["arg1"]] += 1
            c[ins["arg2"]] += 1
        elif op in ("assign", "ifFalse", "param", "return", "alloc"):
            c[ins["arg1"]] += 1
    return c


class Optimizer:
    def __init__(self, instrs, source):
        self.code = [dict(i) for i in instrs]
        self.steps = []
        self.macros = {}
        for m in re.finditer(r"^\s*#\s*define\s+(\w+)\s+(-?\d+(?:\.\d+)?[fF]?)\s*$", source, re.M):
            self.macros[m.group(1)] = m.group(2)

    # ---------- helpers ----------
    def refresh(self, ins):
        ins["text"] = TACGenerator._text(ins["op"], ins["arg1"], ins["arg2"], ins["result"], ins["operator"])

    def snap(self, marks):
        return [{"text": c["text"], "op": c["op"], "mark": marks.get(i, "")} for i, c in enumerate(self.code)]

    def step(self, kind, title, desc, marks):
        self.steps.append({"kind": kind, "title": title, "description": desc, "code": self.snap(marks)})

    # ---------- pass 1: #define constants ----------
    def replace_macros(self):
        for i, ins in enumerate(self.code):
            if ins["op"] in ("call", "label", "goto"):
                continue
            for f in ("arg1", "arg2"):
                v = ins.get(f)
                if v in self.macros:
                    old = ins["text"]
                    ins[f] = self.macros[v]
                    self.refresh(ins)
                    self.step("propagate", f"Replace macro {v}",
                              f"#define {v} is just the number {ins[f]}, so the number is written directly. "
                              f"Before: {old}", {i: "changed"})

    # ---------- pass 2: constant propagation ----------
    def propagate(self):
        changed = False
        counts, consts = Counter(), {}
        for i, ins in enumerate(self.code):
            if ins["result"] is not None and ins["op"] in ("assign", "binop", "call"):
                counts[ins["result"]] += 1
                if ins["op"] == "assign" and is_num(ins["arg1"]):
                    consts[ins["result"]] = (ins["arg1"], i)
        for name, (val, di) in consts.items():
            if counts[name] != 1:
                continue
            for i, ins in enumerate(self.code):
                if i <= di or ins["op"] in ("call", "label", "goto"):
                    continue
                for f in ("arg1", "arg2"):
                    if ins.get(f) == name:
                        old = ins["text"]
                        ins[f] = val
                        self.refresh(ins)
                        changed = True
                        self.step("propagate", f"Replace {name} with {val}",
                                  f"'{name}' is only ever given the value {val}, so its uses can be replaced "
                                  f"by the number. Before: {old}", {i: "changed"})
        return changed

    # ---------- pass 3: constant folding ----------
    def fold(self):
        changed = False
        for i, ins in enumerate(self.code):
            if ins["op"] == "binop" and is_num(ins["arg1"]) and is_num(ins["arg2"]):
                val = fold_value(ins["operator"], ins["arg1"], ins["arg2"])
                if val is None:
                    continue
                old = ins["text"]
                ins.update(op="assign", arg1=val, arg2=None, operator=None)
                self.refresh(ins)
                changed = True
                self.step("fold", f"Calculate {old.split('=')[1].strip()} now",
                          f"Both sides are numbers, so the compiler does the math itself. "
                          f"Before: {old}", {i: "changed"})
        return changed

    # ---------- pass 4: strength reduction / simple algebra ----------
    def strength(self):
        for i, ins in enumerate(self.code):
            if ins["op"] != "binop":
                continue
            a, b, o = ins["arg1"], ins["arg2"], ins["operator"]
            old = ins["text"]
            if o == "*" and (b == "2" or a == "2"):
                x = a if b == "2" else b
                ins.update(arg1=x, arg2=x, operator="+")
                self.refresh(ins)
                self.step("strength", "Strength reduction: multiply by 2",
                          f"Adding a number to itself is cheaper than multiplying. Before: {old}", {i: "changed"})
            elif (o == "*" and b == "1") or (o in ("+", "-") and b == "0") or (o == "/" and b == "1"):
                ins.update(op="assign", arg1=a, arg2=None, operator=None)
                self.refresh(ins)
                self.step("strength", "Remove useless operation",
                          f"Using 1 or 0 here changes nothing, so the operation is dropped. Before: {old}",
                          {i: "changed"})
            elif o == "*" and (a == "0" or b == "0"):
                ins.update(op="assign", arg1="0", arg2=None, operator=None)
                self.refresh(ins)
                self.step("strength", "Multiply by zero",
                          f"Anything times 0 is 0. Before: {old}", {i: "changed"})

    # ---------- pass 5: merge  t = a op b ; x = t  ->  x = a op b ----------
    def merge(self):
        i = 0
        while i < len(self.code) - 1:
            ins, nxt = self.code[i], self.code[i + 1]
            if (ins["op"] == "binop" and TEMP.match(ins["result"] or "")
                    and nxt["op"] == "assign" and nxt["arg1"] == ins["result"]
                    and reads_of(self.code)[ins["result"]] == 1):
                temp, old1, old2 = ins["result"], ins["text"], nxt["text"]
                ins["result"] = nxt["result"]
                self.refresh(ins)
                self.step("merge", f"Remove temporary {temp}",
                          f"'{temp}' was only used to carry a value into '{ins['result']}'. "
                          f"The two lines ({old1}  and  {old2}) become one.",
                          {i: "changed", i + 1: "removed"})
                del self.code[i + 1]
            i += 1

    # ---------- pass 6: dead code removal ----------
    def dead(self):
        while True:
            reads = reads_of(self.code)
            idx = next((i for i, ins in enumerate(self.code)
                        if ins["op"] in ("assign", "binop") and ins["result"] is not None
                        and reads[ins["result"]] == 0), None)
            if idx is None:
                break
            ins = self.code[idx]
            self.step("dead", f"Remove unused '{ins['result']}'",
                      f"'{ins['result']}' is never read anywhere, so the line {ins['text']} does nothing useful.",
                      {idx: "removed"})
            del self.code[idx]

    def run(self):
        self.step("start", "Original three-address code",
                  "These are the instructions from Phase 4. The optimizer now improves them one change at a time.", {})
        original = [c["text"] for c in self.code]
        self.replace_macros()
        for _ in range(10):
            a = self.propagate()
            b = self.fold()
            if not (a or b):
                break
        self.strength()
        self.merge()
        self.dead()
        final = [c["text"] for c in self.code]
        return {
            "steps": self.steps, "original": original, "final": final,
            "final_code": [dict(c) for c in self.code],      # used by Phase 6
            "stats": {"before": len(original), "after": len(final), "changes": len(self.steps) - 1},
            "errors": [],
        }


def optimize_tac(instructions, source):
    return Optimizer(instructions, source).run()