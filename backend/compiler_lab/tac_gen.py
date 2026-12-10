"""Phase 4: walk the syntax tree and emit three-address code (TAC).

Arrays: a declaration like  int a[10];  becomes   alloc a, 40
        a[i] = x          becomes   a[i] = x          (op "astore")
        y = a[i]          becomes   y = a[i]          (op "aload")
Multi-dimensional arrays are flattened row by row: m[i][j] -> m[i*cols + j]
"""

import re
from dataclasses import dataclass, field

UNI = {"≤": "<=", "≥": ">=", "≠": "!=", "＝": "="}


def fix_op(s):
    s = s or ""
    for k, v in UNI.items():
        s = s.replace(k, v)
    return s


# ---------- make any tree shape look the same ----------
@dataclass(eq=False)
class N:
    id: int
    kind: str
    label: str
    attrs: dict
    children: list = field(default_factory=list)
    line: int = 0


def _from_node(n):
    return N(n.id, n.kind, n.label, n.attrs or {}, [_from_node(c) for c in n.children], n.line)


def _from_flat(nodes):
    """nodes: list of dicts (or dict id->dict) where children are ids."""
    items = list(nodes.values()) if isinstance(nodes, dict) else list(nodes)
    by_id = {d["id"]: N(d["id"], d["kind"], d.get("label", ""), d.get("attrs") or {}, [], d.get("line", 0))
             for d in items}
    root = None
    for d in items:
        for cid in d.get("children", []):
            if cid in by_id:
                by_id[d["id"]].children.append(by_id[cid])
        if d.get("parent") is None and root is None:
            root = by_id[d["id"]]
    return root


def find_root(syntax):
    if hasattr(syntax, "kind"):
        return _from_node(syntax)
    if isinstance(syntax, dict):
        for key in ("tree", "ast", "root"):
            v = syntax.get(key)
            if v is None:
                continue
            if hasattr(v, "kind"):
                return _from_node(v)
            if isinstance(v, dict) and "kind" in v and "children" in v and v["children"] and isinstance(v["children"][0], dict):
                return _from_dict_nested(v)
        for key in ("nodes", "tree_nodes"):
            if key in syntax:
                return _from_flat(syntax[key])
    return None


def _from_dict_nested(d):
    return N(d.get("id", 0), d["kind"], d.get("label", ""), d.get("attrs") or {},
             [_from_dict_nested(c) for c in d.get("children", [])], d.get("line", 0))


# ---------- helpers to read names / values / operators ----------
def text_of(n):
    """name or value of Identifier / Literal / VarDecl / Call ..."""
    for k in ("name", "value", "text", "lexeme"):
        if k in n.attrs and n.attrs[k] is not None:
            return str(n.attrs[k])
    parts = n.label.split(" ", 1)
    return parts[1] if len(parts) > 1 else ""


def op_of(n):
    for k in ("op", "operator", "symbol"):
        if k in n.attrs and n.attrs[k]:
            return fix_op(str(n.attrs[k]))
    return fix_op(text_of(n))


# ---------- helpers shared with the semantic phase ----------
MACRO_RE = re.compile(r"^\s*#\s*define\s+(\w+)\s+(-?\d+)\s*$", re.M)


def macros_from(source):
    """#define N 10  ->  {"N": 10}"""
    return {m.group(1): int(m.group(2)) for m in MACRO_RE.finditer(source or "")}


def const_int(n, names=None):
    """Value of a whole-number constant expression (10, N, 2*5, -3 ...) or None if it is not constant."""
    names = names or {}
    k = n.kind
    if k == "Literal":
        if n.attrs.get("literal_type") == "int":
            try:
                return int(str(n.attrs.get("value", "")))
            except ValueError:
                return None
        return None
    if k == "Identifier":
        return names.get(text_of(n))
    if k == "Unary" and len(n.children) == 1:
        v = const_int(n.children[0], names)
        o = op_of(n)
        if v is None:
            return None
        if o == "-":
            return -v
        if o == "+":
            return v
        return None
    if k == "Binary" and len(n.children) == 2:
        a = const_int(n.children[0], names)
        b = const_int(n.children[1], names)
        if a is None or b is None:
            return None
        o = op_of(n)
        if o == "+":
            return a + b
        if o == "-":
            return a - b
        if o == "*":
            return a * b
        if o == "/" and b != 0:
            return int(a / b)
        if o == "%" and b != 0:
            return a % b
        if o == "<<" and 0 <= b < 32:
            return a << b
        return None
    return None


def elem_size(base, pointers=0):
    """Size in bytes of one element of the given C type."""
    if pointers:
        return 8
    w = str(base).split()
    if "char" in w or "bool" in w or "_Bool" in w:
        return 1
    if "short" in w:
        return 2
    if "double" in w or "long" in w:
        return 8
    return 4


ESC = {"n": 10, "t": 9, "r": 13, "0": 0, "\\": 92, '"': 34, "'": 39}


def decode_string(s):
    """'hi\\n' -> [104, 105, 10]"""
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append(ESC.get(s[i + 1], ord(s[i + 1])))
            i += 2
        else:
            out.append(ord(s[i]))
            i += 1
    return out


# ---------- the generator ----------
class TACGenerator:
    def __init__(self, macros=None):
        self.code = []
        self.t = 0
        self.l = 0
        self.macros = macros or {}
        self.arrays = {}        # array name -> list of dimension sizes (as text/places)
        self.elem_sizes = {}    # array / pointer name -> bytes per element
        self.array_bytes = {}   # array name -> total bytes (when constant)

    def temp(self):
        self.t += 1
        return f"t{self.t}"

    def new_label(self):
        self.l += 1
        return f"L{self.l}"

    def emit(self, node, op, arg1=None, arg2=None, result=None, operator=None, note="", extra=None):
        ins = {
            "op": op, "arg1": arg1, "arg2": arg2, "result": result, "operator": operator,
            "line": node.line, "node_id": node.id, "note": note,
            "text": self._text(op, arg1, arg2, result, operator),
        }
        if extra:
            ins.update(extra)
        self.code.append(ins)

    @staticmethod
    def _text(op, a1, a2, res, operator):
        if op == "label":   return f"{res}:"
        if op == "goto":    return f"goto {res}"
        if op == "ifFalse": return f"ifFalse {a1} goto {res}"
        if op == "param":   return f"param {a1}"
        if op == "call":    return f"{res} = call {a1}, {a2}"
        if op == "return":  return f"return {a1}" if a1 is not None else "return"
        if op == "alloc":   return f"alloc {res}, {a1}"
        if op == "aload":   return f"{res} = {a1}[{a2}]"
        if op == "astore":  return f"{res}[{a2}] = {a1}"
        if op == "binop":   return f"{res} = {a1} {operator} {a2}"
        return f"{res} = {a1}"

    # ----- arrays -----
    def index_chain(self, n):
        """m[i][j] -> (node of m, [node of i, node of j])"""
        idxs = []
        while n.kind == "Index":
            idxs.append(n.children[1])
            n = n.children[0]
        idxs.reverse()
        return n, idxs

    def element_offset(self, node, base, idxs):
        """Element number inside the array. For m[i][j] this is  i * cols + j."""
        dims = self.arrays.get(base)
        offset = None
        for pos, ix in enumerate(idxs):
            v = self.expr(ix)
            if offset is None:
                offset = v
            else:
                d = dims[pos] if dims and pos < len(dims) else "1"
                t1 = self.temp()
                self.emit(node, "binop", offset, d, t1, "*", f"Skip whole rows: {offset} * {d}.")
                t2 = self.temp()
                self.emit(node, "binop", t1, v, t2, "+", f"Then move {v} elements into the row.")
                offset = t2
        return offset

    def flatten_init(self, lst, dims, level, base, out):
        """Turn {{1,2},{3,4}} into [(0,1),(1,2),(2,3),(3,4)] (element number, value node)."""
        stride = 1
        for d in dims[level + 1:]:
            stride *= d
        pos = 0
        for item in lst.children:
            if item.kind == "InitList" and level + 1 < len(dims):
                self.flatten_init(item, dims, level + 1, base + pos * stride, out)
            else:
                out.append((base + pos, item))
            pos += 1

    def declare_var(self, c):
        name = text_of(c)
        a = c.attrs
        dim_texts = a.get("dim_sizes") or []
        n_sizes = a.get("size_exprs", 0)
        size_nodes = c.children[:n_sizes]
        inits = c.children[n_sizes:]
        ptrs = a.get("pointers", 0)
        base = a.get("type", "int")

        # ---- ordinary variable, pointer or reference ----
        if not dim_texts:
            if ptrs:
                self.elem_sizes[name] = elem_size(base, ptrs - 1)
            if inits:
                init = inits[0]
                if init.kind == "InitList":
                    init = init.children[0] if init.children else None
                if init is not None:
                    v = self.expr(init)
                    self.emit(c, "assign", v, None, name, None, f"Declare {name} and give it its first value.")
            return

        # ---- array ----
        esz = elem_size(base, ptrs)
        self.elem_sizes[name] = esz
        init = inits[0] if inits else None
        it = iter(size_nodes)
        consts, dim_nodes = [], []
        for txt in dim_texts:
            if txt == "":
                consts.append(None)
                dim_nodes.append(None)
            else:
                node = next(it, None)
                consts.append(const_int(node, self.macros) if node is not None else None)
                dim_nodes.append(node)
        if consts[0] is None and dim_texts[0] == "" and init is not None:
            if init.kind == "InitList":
                consts[0] = len(init.children)
            elif init.kind == "Literal" and init.attrs.get("literal_type") == "string":
                consts[0] = len(decode_string(str(init.attrs.get("value", "")))) + 1

        places = []
        for v, node in zip(consts, dim_nodes):
            if v is not None:
                places.append(str(v))
            elif node is not None:
                places.append(self.expr(node))      # size only known at run time
            else:
                places.append("1")

        if all(v is not None for v in consts):
            total = esz
            for v in consts:
                total *= v
            self.array_bytes[name] = total
            shape = " x ".join(str(v) for v in consts)
            self.emit(c, "alloc", str(total), None, name, None,
                      f"Reserve {total} bytes for the array {name}: {shape} element(s) of {esz} byte(s) each.",
                      {"elem_size": esz})
        else:
            tot = None
            for p in places:
                if tot is None:
                    tot = p
                else:
                    t = self.temp()
                    self.emit(c, "binop", tot, p, t, "*", f"Multiply the dimension sizes: {tot} * {p}.")
                    tot = t
            t = self.temp()
            self.emit(c, "binop", tot, str(esz), t, "*", f"Each element takes {esz} byte(s): {tot} * {esz}.")
            self.emit(c, "alloc", t, None, name, None,
                      f"The size of {name} is only known at run time, so {t} bytes are reserved while the program runs.",
                      {"elem_size": esz})
        self.arrays[name] = places

        if init is None:
            return
        if init.kind == "InitList":
            int_dims = [v if v is not None else 1 for v in consts]
            flat = []
            self.flatten_init(init, int_dims, 0, 0, flat)
            for off, node in flat:
                v = self.expr(node)
                self.emit(node, "astore", v, str(off), name, None,
                          f"Store the value into element {off} of {name}.", {"elem_size": esz})
        elif init.kind == "Literal" and init.attrs.get("literal_type") == "string":
            codes = decode_string(str(init.attrs.get("value", ""))) + [0]
            for off, ch in enumerate(codes):
                note = "The end-of-string marker (0)." if ch == 0 else f"Character number {off} of the string."
                self.emit(init, "astore", str(ch), str(off), name, None, note, {"elem_size": esz})
        # any other initializer is a semantic error (reported in Phase 3), so nothing is generated

    # ----- expressions: return the place that holds the value -----
    def sizeof(self, n):
        if n.attrs.get("of") == "type":
            t = str(n.attrs.get("type", "int"))
            return elem_size(t.replace("*", "").replace("&", "").strip(), t.count("*"))
        child = n.children[0] if n.children else None
        if child is not None and child.kind == "Identifier":
            name = text_of(child)
            if self.array_bytes.get(name):
                return self.array_bytes[name]
            return 8 if name in self.elem_sizes else 4
        if child is not None and child.kind == "Index":
            base, _ = self.index_chain(child)
            return self.elem_sizes.get(text_of(base), 4)
        return 4

    def expr(self, n):
        k = n.kind
        if k == "Literal":
            if n.attrs.get("literal_type") in ("string", "char"):
                return str(n.attrs.get("text", text_of(n)))     # keep the quotes
            return text_of(n)
        if k == "Identifier":
            return text_of(n)

        if k == "Binary":
            a = self.expr(n.children[0])
            b = self.expr(n.children[1])
            o = op_of(n)
            t = self.temp()
            self.emit(n, "binop", a, b, t, o, f"Compute {a} {o} {b} and keep it in temporary {t}.")
            return t

        if k == "Unary":
            o = op_of(n)
            child = n.children[0]
            if o in ("++", "--") and child.kind == "Identifier":
                name = self.expr(child)
                real = "+" if o == "++" else "-"
                t = self.temp()
                self.emit(n, "binop", name, "1", t, real,
                          f"{name}{o} means {name} = {name} {real} 1. Compute the new value first.")
                self.emit(n, "assign", t, None, name, None, f"Store the new value back into {name}.")
                return name
            if o == "&" and child.kind == "Identifier":
                name = self.expr(child)
                t = self.temp()
                self.emit(n, "assign", f"&{name}", None, t, None, f"& takes the address of {name}.")
                return t
            if o == "*":
                p = self.expr(child)
                t = self.temp()
                self.emit(n, "aload", p, "0", t, None, f"* reads the value that {p} points to.",
                          {"elem_size": self.elem_sizes.get(p, 4)})
                return t
            a = self.expr(child)
            t = self.temp()
            self.emit(n, "binop", "0" if o == "-" else a, a if o == "-" else "", t, o,
                      f"Apply unary {o} to {a}.")
            return t

        if k == "Index":
            base_node, idxs = self.index_chain(n)
            base = self.expr(base_node)
            off = self.element_offset(n, base, idxs)
            t = self.temp()
            self.emit(n, "aload", base, off, t, None,
                      f"Read element {off} of {base} into {t}.", {"elem_size": self.elem_sizes.get(base, 4)})
            return t

        if k == "SizeOf":
            return str(self.sizeof(n))

        if k == "Cast":
            return self.expr(n.children[-1])

        if k == "Assign":
            return self.assign(n)

        if k == "Call":
            fname = text_of(n)
            args = n.children
            if args and args[0].kind == "Identifier" and text_of(args[0]) == fname:
                args = args[1:]                      # first child is just the function name
            places = [self.expr(a) for a in args]
            for p in places:
                self.emit(n, "param", p, None, None, None, "Push one argument for the call.")
            t = self.temp()
            self.emit(n, "call", fname, str(len(places)), t, None,
                      f"Call {fname} with {len(places)} argument(s).")
            return t

        # unknown expression: try its first child
        if n.children:
            return self.expr(n.children[0])
        return text_of(n)

    def assign(self, n):
        left = n.children[0]
        o = op_of(n)                                  # "=", "+=", "-=" ...
        if left.kind == "Index":                      # a[i] = value
            base_node, idxs = self.index_chain(left)
            base = self.expr(base_node)
            off = self.element_offset(left, base, idxs)
            value = self.expr(n.children[1])
            sz = {"elem_size": self.elem_sizes.get(base, 4)}
            if o and o != "=":
                cur = self.temp()
                self.emit(left, "aload", base, off, cur, None, f"Read the old value of {base}[{off}].", sz)
                t = self.temp()
                self.emit(n, "binop", cur, value, t, o[:-1], f"{o} is shorthand for x = x {o[:-1]} ...")
                value = t
            self.emit(n, "astore", value, off, base, None, f"Store the value into element {off} of {base}.", sz)
            return value
        target = self.expr(left)
        value = self.expr(n.children[1])
        if o and o != "=":
            real = o[:-1]
            t = self.temp()
            self.emit(n, "binop", target, value, t, real,
                      f"{o} is shorthand for {target} = {target} {real} ...")
            value = t
        self.emit(n, "assign", value, None, target, None, f"Store the result into {target}.")
        return target

    # ----- statements -----
    def stmt(self, n):
        k = n.kind

        if k in ("Program", "Block", "TranslationUnit"):
            for c in n.children:
                self.stmt(c)

        elif k == "FunctionDef":
            for c in n.children:
                if c.kind == "Params":                # remember the element size of pointer / array parameters
                    for p in c.children:
                        if p.kind == "Param" and text_of(p):
                            ptrs = p.attrs.get("pointers", 0)
                            if p.attrs.get("dims"):
                                self.elem_sizes[text_of(p)] = elem_size(p.attrs.get("type", "int"), ptrs)
                            elif ptrs:
                                self.elem_sizes[text_of(p)] = elem_size(p.attrs.get("type", "int"), ptrs - 1)
            for c in n.children:
                if c.kind == "Block":
                    self.stmt(c)

        elif k == "Declaration":
            for c in n.children:
                if c.kind == "VarDecl":
                    self.declare_var(c)

        elif k == "ExprStmt":
            for c in n.children:
                self.expr(c)

        elif k == "For":
            init, cond, upd, body = n.children[0], n.children[1], n.children[2], n.children[3]
            top, end = self.new_label(), self.new_label()
            self.stmt(init)
            self.emit(n, "label", result=top, note="Loop start. The condition is checked here every time.")
            c = self.expr(cond)
            self.emit(n, "ifFalse", c, None, end, None, f"If the condition is false, leave the loop to {end}.")
            self.stmt(body)
            self.expr(upd)
            self.emit(n, "goto", result=top, note="Go back and test the condition again.")
            self.emit(n, "label", result=end, note="Loop exit.")

        elif k == "While":
            top, end = self.new_label(), self.new_label()
            self.emit(n, "label", result=top, note="Loop start.")
            c = self.expr(n.children[0])
            self.emit(n, "ifFalse", c, None, end, None, f"If false, leave the loop to {end}.")
            self.stmt(n.children[1])
            self.emit(n, "goto", result=top, note="Go back and test again.")
            self.emit(n, "label", result=end, note="Loop exit.")

        elif k == "If":
            els, end = self.new_label(), self.new_label()
            c = self.expr(n.children[0])
            self.emit(n, "ifFalse", c, None, els, None, f"If false, skip to {els}.")
            self.stmt(n.children[1])
            if len(n.children) > 2:
                self.emit(n, "goto", result=end, note="Skip the else part.")
                self.emit(n, "label", result=els, note="Else part starts.")
                self.stmt(n.children[2])
                self.emit(n, "label", result=end, note="End of if/else.")
            else:
                self.emit(n, "label", result=els, note="End of if.")

        elif k == "Return":
            v = self.expr(n.children[0]) if n.children else None
            self.emit(n, "return", v, None, None, None, "Return from the function.")

        elif k in ("Preprocessor", "Type", "Empty", "StructDef", "StructDecl", "Typedef",
                   "FunctionDecl", "UsingDecl"):
            pass

        else:
            # unknown statement: just visit its children so nothing crashes
            for c in n.children:
                self.stmt(c)


def generate_tac(syntax, source=""):
    root = find_root(syntax)
    if root is None:
        raise ValueError("could not find the syntax tree inside the syntax result")
    g = TACGenerator(macros_from(source))
    g.stmt(root)
    return g.code