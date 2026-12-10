"""Phase 6: turn the optimized three-address code into pseudo-assembly.

Arrays get one block of memory:   a: .space 40
Element access:  a[2]  ->  LOAD R1, a+8      (constant index: offset worked out at compile time)
                 a[i]  ->  LOAD R2, i / MUL R2, #4 / LOAD R1, a[R2]
"""

import re

NUM = re.compile(r"^-?\d+(\.\d+)?[fFlLuU]*$")
NAME = re.compile(r"^[A-Za-z_]\w*$")

ARITH = {"+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV", "%": "MOD",
         "&": "AND", "|": "OR", "^": "XOR", "<<": "SHL", ">>": "SHR",
         "&&": "AND", "||": "OR"}
COMPARE = {"<": "SETLT", ">": "SETGT", "<=": "SETLE", ">=": "SETGE", "==": "SETEQ", "!=": "SETNE"}


def fmt(mn, args=""):
    return f"    {mn:<6}{args}".rstrip()


class CodeGen:
    def __init__(self, instrs):
        self.instrs = instrs
        self.steps = []
        self.strings = {}
        self.arrays = {}          # array name -> bytes (None when only known at run time)

    # ---------- helpers ----------
    def val(self, v):
        """How an operand is written in assembly."""
        v = str(v)
        if v.startswith('"'):
            return self.strings.get(v, v)
        if NUM.match(v):
            return "#" + v
        return v

    def collect(self):
        names, strings, arrays = [], [], {}
        for ins in self.instrs:
            op = ins["op"]
            if op in ("label", "goto"):
                continue
            if op == "alloc":
                size = str(ins.get("arg1"))
                arrays[ins["result"]] = int(float(size)) if NUM.match(size) else None
                fields = [ins.get("arg1")]
            elif op == "call":
                fields = [ins.get("result")]
            elif op in ("binop", "aload", "astore"):
                fields = [ins.get("arg1"), ins.get("arg2"), ins.get("result")]
            elif op == "assign":
                fields = [ins.get("arg1"), ins.get("result")]
            else:  # ifFalse, param, return
                fields = [ins.get("arg1")]
            for v in fields:
                if v in (None, ""):
                    continue
                v = str(v)
                if v.startswith('"'):
                    if v not in strings:
                        strings.append(v)
                elif NUM.match(v):
                    continue
                elif NAME.match(v) and v not in names:
                    names.append(v)
        names = [n for n in names if n not in arrays]      # arrays get .space, not .word
        return names, strings, arrays

    def add(self, kind, title, desc, idx, asm):
        tac = self.instrs[idx]["text"] if idx >= 0 else None
        self.steps.append({"kind": kind, "title": title, "description": desc,
                           "tac_index": idx, "tac": tac, "asm": asm})

    def element(self, base, idx, size):
        """(setup lines, operand) that reach element `idx` of `base`."""
        idx = str(idx)
        if base in self.arrays:
            if NUM.match(idx):
                off = int(float(idx)) * size
                return [], (f"{base}+{off}" if off else base), \
                    f"Index {idx} is a constant, so its position ({idx} x {size} = {off} bytes) is worked out at compile time."
            return [fmt("LOAD", f"R2, {self.val(idx)}"), fmt("MUL", f"R2, #{size}")], f"{base}[R2]", \
                f"The index is only known at run time, so it is multiplied by the element size ({size} bytes) to get the byte position."
        # a pointer variable: load its address, then add the byte position
        return ([fmt("LOAD", f"R2, {self.val(idx)}"), fmt("MUL", f"R2, #{size}"),
                 fmt("LOAD", f"R3, {base}"), fmt("ADD", "R3, R2")], "[R3]",
                f"{base} holds an address, so the byte position is added to it.")

    # ---------- one TAC instruction -> assembly ----------
    def gen(self, idx, ins):
        op = ins["op"]
        a1, a2, res, o = ins.get("arg1"), ins.get("arg2"), ins.get("result"), ins.get("operator")

        if op == "alloc":
            if NUM.match(str(a1)):
                self.add("data", f"Array {res}",
                         f"{res} is an array, so it gets all {a1} bytes in one block (.space {a1}) in the .data "
                         f"section above, instead of a single .word.", idx, [])
            else:
                self.add("data", f"Allocate {res}",
                         f"The size of {res} is only known when the program runs, so the byte count is loaded "
                         f"and ALLOC makes room for it.", idx,
                         [fmt("LOAD", f"R1, {self.val(a1)}"), fmt("ALLOC", f"{res}, R1")])

        elif op == "aload":
            size = ins.get("elem_size", 4)
            setup, operand, why = self.element(a1, a2, size)
            self.add("move", f"Read {a1}[{a2}]",
                     f"{why} The element is loaded into R1 and stored in {res}.",
                     idx, setup + [fmt("LOAD", f"R1, {operand}"), fmt("STORE", f"{res}, R1")])

        elif op == "astore":
            size = ins.get("elem_size", 4)
            setup, operand, why = self.element(res, a2, size)
            self.add("move", f"Write {res}[{a2}]",
                     f"{why} The value is loaded into R1 and stored into that element.",
                     idx, [fmt("LOAD", f"R1, {self.val(a1)}")] + setup + [fmt("STORE", f"{operand}, R1")])

        elif op == "assign":
            self.add("move", f"Copy into {res}",
                     f"'{res} = {a1}' is a copy. The CPU cannot copy memory to memory directly, "
                     f"so the value goes into register R1 first, then is stored into {res}.",
                     idx, [fmt("LOAD", f"R1, {self.val(a1)}"), fmt("STORE", f"{res}, R1")])

        elif op == "binop" and a2 in ("", None):          # unary operator
            mn = "NOT"
            self.add("arith", f"Unary {o}",
                     f"Load {a1} into R1, apply {mn} to it, and store the result in {res}.",
                     idx, [fmt("LOAD", f"R1, {self.val(a1)}"), fmt(mn, "R1"), fmt("STORE", f"{res}, R1")])

        elif op == "binop" and o in COMPARE:
            sm = COMPARE[o]
            self.add("compare", f"Compare {a1} {o} {a2}",
                     f"Load both values into registers, CMP compares them, then {sm} puts 1 (true) "
                     f"or 0 (false) into R1. That answer is stored in {res}.",
                     idx, [fmt("LOAD", f"R1, {self.val(a1)}"), fmt("LOAD", f"R2, {self.val(a2)}"),
                           fmt("CMP", "R1, R2"), fmt(sm, "R1"), fmt("STORE", f"{res}, R1")])

        elif op == "binop":
            mn = ARITH.get(o, "OP")
            self.add("arith", f"Calculate {a1} {o} {a2}",
                     f"Load the operands into R1 and R2. One {mn} instruction does the work and keeps "
                     f"the answer in R1. Then R1 is stored into {res}.",
                     idx, [fmt("LOAD", f"R1, {self.val(a1)}"), fmt("LOAD", f"R2, {self.val(a2)}"),
                           fmt(mn, "R1, R2"), fmt("STORE", f"{res}, R1")])

        elif op == "label":
            self.add("label", f"Label {res}",
                     "A label is just a name for this position, so jump instructions know where to land.",
                     idx, [f"{res}:"])

        elif op == "goto":
            self.add("branch", f"Jump to {res}",
                     f"JMP always jumps to {res}. This is how a loop goes back to its start.",
                     idx, [fmt("JMP", res)])

        elif op == "ifFalse":
            self.add("branch", f"Jump to {res} if false",
                     f"If {a1} is 0 (false), jump to {res}. We load the value, compare it with 0, "
                     f"and JE (jump if equal) sends the program to {res}.",
                     idx, [fmt("LOAD", f"R1, {self.val(a1)}"), fmt("CMP", "R1, #0"), fmt("JE", res)])

        elif op == "param":
            self.add("call", f"Push argument {a1}",
                     "Arguments are pushed onto the stack before the function is called.",
                     idx, [fmt("PUSH", self.val(a1))])

        elif op == "call":
            self.add("call", f"Call {a1}",
                     f"CALL runs {a1}. Afterwards {a2} argument(s) are removed from the stack "
                     f"(ADD SP), and the returned value, which arrives in R0, is stored in {res}.",
                     idx, [fmt("CALL", a1), fmt("ADD", f"SP, #{a2}"), fmt("STORE", f"{res}, R0")])

        elif op == "return":
            asm = ([fmt("LOAD", f"R0, {self.val(a1)}")] if a1 not in (None, "") else []) + [fmt("RET")]
            self.add("ret", "Return from the function",
                     "The return value goes into R0, which is where callers look for it, then RET leaves the function.",
                     idx, asm)

    def run(self):
        names, strings, arrays = self.collect()
        self.arrays = arrays
        for i, s in enumerate(strings):
            self.strings[s] = f"S{i + 1}"

        self.add("start", "The target machine",
                 "Our imaginary CPU has a few registers: R0 holds the return value, R1 and R2 are "
                 "working registers. It can only calculate on registers, so every value is LOADed "
                 "from memory first and STOREd back after.", -1, [])

        fixed = {n: b for n, b in arrays.items() if b is not None}
        data = [".data"]
        data += [f"    {self.strings[s]}: .string {s}" for s in strings]
        data += [f"    {n}: .space {b}" for n, b in fixed.items()]
        data += [f"    {n}: .word 0" for n in names]
        data += [".text", "main:"]
        self.add("data", "Reserve memory",
                 f"Every variable and temporary gets a memory slot (.word). Each array gets one block "
                 f"(.space, in bytes). Text strings get a label too. That is {len(names)} variable(s)/temporaries, "
                 f"{len(fixed)} array(s) and {len(strings)} string(s). .text then starts the program code.", -1, data)

        for idx, ins in enumerate(self.instrs):
            self.gen(idx, ins)

        asm = [l for s in self.steps for l in s["asm"]]
        regs = sorted(set(re.findall(r"\bR\d\b", "\n".join(asm))))
        return {
            "steps": self.steps,
            "tac": [{"text": i["text"], "op": i["op"]} for i in self.instrs],
            "asm": asm,
            "stats": {
                "tac": len(self.instrs),
                "asm": sum(1 for l in asm if l.startswith("    ") and ":" not in l.split()[0]),
                "registers": len(regs),
                "data": len(names) + len(strings) + len(fixed),
            },
            "errors": [],
        }


def generate_code(instructions):
    return CodeGen(instructions).run()