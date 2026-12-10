"""Phase 3: walk the syntax tree, fill a symbol table, report real semantic errors.

Declarations understood: variables, pointers, references, arrays (1D, 2D, N-D, unsized),
initializer lists, strings, function parameters (incl. array parameters), prototypes, structs.
"""

import re
from math import prod

from .tac_gen import find_root, text_of, const_int, decode_string

# names we allow without a declaration (standard library)
BUILTINS = {"printf", "scanf", "puts", "malloc", "free", "strlen", "strcpy", "strcmp",
            "sqrt", "pow", "abs", "main", "NULL", "cout", "cin", "endl", "std", "string",
            "getchar", "putchar", "exit", "rand", "srand", "memset", "memcpy"}

BASIC_TYPES = {"void", "char", "short", "int", "long", "float", "double", "signed", "unsigned", "_Bool", "bool"}

STMT_USES = ("ExprStmt", "Return")


class Semantic:
    def __init__(self, source):
        self.lines = source.splitlines()
        self.steps = []
        self.issues = []
        self.table = []                       # symbol table (only grows, so you can see it fill up)
        self.scopes = [("global", {})]        # stack of (scope name, {identifier: info})
        self.macros = {}                      # #define N 10  ->  {"N": 10}

    # ---------- helpers ----------
    def snippet(self, n):
        i = getattr(n, "line", 0)
        return self.lines[i - 1].strip() if 1 <= i <= len(self.lines) else ""

    def add_step(self, title, desc, node):
        self.steps.append({
            "title": title, "description": desc, "codeSnippet": self.snippet(node),
            "symbols": [dict(s) for s in self.table],
        })

    def error(self, node, msg):
        self.issues.append({"line": node.line, "col": None, "message": msg})

    def push(self, name):
        self.scopes.append((name, {}))

    def pop(self):
        if len(self.scopes) > 1:
            self.scopes.pop()

    def lookup(self, name):
        for _, d in reversed(self.scopes):
            if name in d:
                return d[name]
        return None

    def declare(self, name, typ, node, kind="variable", category="variable", dims=None, size=None):
        scope, d = self.scopes[-1]
        if name in d:
            if d[name]["category"] == "function" and category == "function":
                return True                   # a prototype followed by the definition is fine
            self.error(node, f"'{name}' is already declared in scope '{scope}'.")
            return False
        d[name] = {"type": typ, "kind": kind, "category": category, "dims": dims or []}
        self.table.append({"name": name, "type": typ, "scope": scope, "line": node.line,
                           "kind": kind, "size": size})
        return True

    def names_used(self, n, out):
        if n.kind == "Identifier":
            out.append((text_of(n), n))
            return
        kids = n.children
        if n.kind == "Call" and kids and kids[0].kind == "Identifier":
            kids = kids[1:]                   # first child is just the function name
            fname = text_of(n.children[0])
            if fname not in BUILTINS and self.lookup(fname) is None:
                self.error(n, f"Function '{fname}' is used but never declared.")
        for c in kids:
            self.names_used(c, out)

    def check_uses(self, n, what, show_step=True):
        self.check_array_use(n)
        used = []
        self.names_used(n, used)
        seen, ok, bad = set(), [], []
        for name, node in used:
            if name in seen or "::" in name:
                continue
            seen.add(name)
            if self.lookup(name) is not None or name in BUILTINS:
                ok.append(name)
            else:
                bad.append(name)
                self.error(node, f"'{name}' is used before it is declared.")
        if show_step and seen:
            desc = ""
            if ok:
                desc += f"Looked up {', '.join(ok)} in the symbol table. They are declared and visible here. "
            if bad:
                desc += f"ERROR: {', '.join(bad)} not found in any scope."
            self.add_step(f"Check names used in {what}", desc.strip(), n)

    # ---------- array checks inside expressions ----------
    def check_array_use(self, n):
        if n.kind == "Assign" and n.children and n.children[0].kind == "Identifier":
            name = text_of(n.children[0])
            info = self.lookup(name)
            if info and info["category"] == "array":
                self.error(n, f"Cannot assign to the whole array '{name}'. Assign to one element, like {name}[0] = ...")
        if n.kind == "Index":
            idx_nodes, base = [], n
            while base.kind == "Index":
                idx_nodes.append(base.children[1])
                base = base.children[0]
            idx_nodes.reverse()
            if base.kind == "Identifier":
                name = text_of(base)
                info = self.lookup(name)
                if info is not None:
                    if info["category"] not in ("array", "pointer"):
                        self.error(n, f"'{name}' is not an array or pointer, so it cannot be used with [ ].")
                    elif info["category"] == "array":
                        dims = info["dims"]
                        if len(idx_nodes) > len(dims):
                            self.error(n, f"Too many indices for '{name}': it has {len(dims)} dimension(s) but {len(idx_nodes)} were used.")
                        for pos, ix in enumerate(idx_nodes[:len(dims)]):
                            v = const_int(ix, self.macros)
                            if v is not None and dims[pos] is not None and not (0 <= v < dims[pos]):
                                self.error(ix, f"Index {v} is out of range for '{name}' (valid: 0 to {dims[pos] - 1}).")
            for ix in idx_nodes:
                self.check_array_use(ix)
            if base.kind != "Identifier":
                self.check_array_use(base)
            return
        for c in n.children:
            self.check_array_use(c)

    # ---------- declarations ----------
    def check_init_list(self, lst, dims, level, name, node):
        size = dims[level] if level < len(dims) else None
        cap = size
        has_scalar = any(i.kind != "InitList" for i in lst.children)
        if size is not None and level + 1 < len(dims) and has_scalar and all(d is not None for d in dims[level:]):
            cap = prod(dims[level:])          # braces left out: {1,2,3,4} for int m[2][2]
        if cap is not None and len(lst.children) > cap:
            self.error(node, f"Too many initializers for '{name}': {len(lst.children)} value(s) for a size of {cap}.")
        for item in lst.children:
            if item.kind == "InitList":
                if level + 1 >= len(dims):
                    self.error(node, f"Too many braces in the initializer of '{name}'.")
                else:
                    self.check_init_list(item, dims, level + 1, name, node)

    def declare_var(self, c):
        a = c.attrs
        name = text_of(c)
        quals = a.get("quals") or []
        decl_kind = a.get("decl_kind", "variable")
        dim_txt = a.get("dim_sizes") or []
        n_sizes = a.get("size_exprs", 0)
        size_nodes = c.children[:n_sizes]
        inits = c.children[n_sizes:]
        init = inits[0] if inits else None
        ptrs = a.get("pointers", 0)
        base = a.get("type", "int")
        typ = " ".join(quals + [a.get("type_display", base)])
        scope = self.scopes[-1][0]

        # names used in sizes and initial values must exist
        for node in c.children:
            self.check_uses(node, f"the declaration of {name}", show_step=False)

        if base == "void" and not ptrs and not a.get("ref") and not dim_txt:
            self.error(c, f"Variable '{name}' cannot have type void.")
        if decl_kind == "reference" and init is None:
            self.error(c, f"Reference '{name}' must be initialized when it is declared.")

        dims, non_const = [], False
        if dim_txt:
            it = iter(size_nodes)
            for i, txt in enumerate(dim_txt):
                if txt == "":
                    dims.append(None)
                    if i > 0:
                        self.error(c, f"Array '{name}': only the first dimension may be left empty.")
                    continue
                sn = next(it, None)
                if sn is None:
                    dims.append(None)
                    continue
                if sn.kind == "Literal" and sn.attrs.get("literal_type") != "int":
                    self.error(c, f"Array '{name}': the size must be a whole number, not {txt}.")
                    dims.append(None)
                    continue
                v = const_int(sn, self.macros)
                if v is None:
                    non_const = True
                    dims.append(None)
                elif v <= 0:
                    self.error(c, f"Array '{name}' has size {v}; the size must be greater than 0.")
                    dims.append(None)
                else:
                    dims.append(v)

            is_string = init is not None and init.kind == "Literal" and init.attrs.get("literal_type") == "string"
            if init is None:
                if dim_txt[0] == "":
                    self.error(c, f"Array '{name}' has no size and no initializer, so the compiler cannot know how big it is.")
            elif init.kind == "InitList":
                if dim_txt[0] == "":
                    dims[0] = len(init.children)
                self.check_init_list(init, dims, 0, name, c)
            elif is_string:
                length = len(decode_string(str(init.attrs.get("value", ""))))
                if "char" not in base.split() or ptrs:
                    self.error(c, f"Array '{name}' of type {typ} cannot be initialized with a string; only char arrays can.")
                elif dim_txt[0] == "":
                    dims[0] = length + 1
                elif dims[0] is not None and length > dims[0]:
                    self.error(c, f"The string is too long for '{name}': {length} character(s) do not fit in size {dims[0]}.")
            else:
                self.error(c, f"Array '{name}' must be initialized with a brace list such as {{1, 2, 3}}, not with a single value.")
            category = "array"
        else:
            if init is not None and init.kind == "InitList" and len(init.children) > 1 \
                    and not ptrs and all(w in BASIC_TYPES for w in base.split()):
                self.error(c, f"'{name}' is a single variable but the initializer has {len(init.children)} values.")
            category = "pointer" if ptrs else "variable"

        size_txt = "x".join("?" if d is None else str(d) for d in dims) if dim_txt else None
        ok = self.declare(name, typ, c, kind=decl_kind, category=category, dims=dims, size=size_txt)
        if ok:
            if category == "array":
                total = prod(dims) if dims and all(d is not None for d in dims) else None
                desc = f"'{name}' is a {decl_kind} of type {typ}"
                desc += f" with {total} element(s)." if total else "."
                if non_const:
                    desc += " Its size is not a compile-time constant, so it is sized when the program runs."
                desc += f" It is added to the symbol table in scope '{scope}'."
                title = f"Declare {decl_kind} {name}"
            else:
                desc = f"'{name}' is added to the symbol table as {typ} in scope '{scope}'."
                title = f"Declare {typ} {name}"
                if decl_kind not in ("variable",):
                    title = f"Declare {decl_kind} {name}"
            if init is not None:
                desc += " Its initializer was checked."
            self.add_step(title, desc, c)

    # ---------- walking ----------
    def walk(self, n):
        k = n.kind

        if k in ("Program", "TranslationUnit"):
            for c in n.children:
                self.walk(c)

        elif k == "Preprocessor":
            s = n.label + " " + " ".join(str(v) for v in n.attrs.values())
            m = re.search(r"define\s+(\w+)\s*(.*)", s)
            if m:
                name, val = m.group(1), m.group(2).strip().split(" ")[0]
                typ = "const int" if val.isdigit() else "macro"
                if val.isdigit():
                    self.macros[name] = int(val)
                if self.declare(name, typ, n, kind="macro"):
                    self.add_step(f"Record macro {name}",
                                  f"#define {name} adds a constant to the global scope.", n)

        elif k == "FunctionDecl":
            self.declare(text_of(n), "function", n, kind="function", category="function")

        elif k == "FunctionDef":
            fname = text_of(n)
            self.declare(fname, "function", n, kind="function", category="function")
            self.push(fname)
            self.add_step(f"Enter function {fname}",
                          f"A new scope '{fname}' is opened. Names declared inside live only here.", n)

            params = []
            for c in n.children:
                if c.kind in ("Param", "Parameter"):
                    params.append(c)
                elif c.kind == "Params":   # parameters live inside a Params node
                    params.extend(x for x in c.children if x.kind in ("Param", "Parameter"))
            for c in params:
                pname = text_of(c)
                if not pname:
                    continue
                a = c.attrs
                typ = a.get("type_display") or next((text_of(x) for x in c.children if x.kind == "Type"), "int")
                is_array = bool(a.get("dims"))
                category = "pointer" if (is_array or a.get("pointers")) else "variable"
                kind = "array parameter" if is_array else "parameter"
                if self.declare(pname, typ, c, kind=kind, category=category):
                    note = " An array parameter is really a pointer to the first element." if is_array else ""
                    self.add_step(f"Declare parameter {pname}", f"Parameter of type {typ}.{note}", c)
            for c in n.children:
                if c.kind == "Block":
                    for s in c.children:
                        self.walk(s)
            self.pop()

        elif k == "StructDef":
            self.push(f"{n.attrs.get('keyword', 'struct')} {n.attrs.get('tag') or 'anonymous'}")
            for c in n.children:
                self.walk(c)
            self.pop()

        elif k == "Declaration":
            for c in n.children:
                if c.kind == "VarDecl":
                    self.declare_var(c)
                elif c.kind == "StructDef":
                    self.walk(c)

        elif k in STMT_USES:
            self.check_uses(n, "this statement" if k == "ExprStmt" else "the return value")

        elif k == "For":
            self.push("for-loop")
            self.add_step("Enter for-loop", "A new scope 'for-loop' is opened for the loop variable.", n)
            init, cond, upd, body = n.children[:4]
            if init.kind == "Declaration":
                self.walk(init)
            elif init.kind != "Empty":
                self.check_uses(init, "the loop initializer")
            self.check_uses(cond, "the loop condition")
            self.check_uses(upd, "the loop update")
            for s in (body.children if body.kind == "Block" else [body]):
                self.walk(s)
            self.pop()
            self.add_step("Leave for-loop", "The loop scope is closed, so 'i' is no longer visible after the loop.", n)

        elif k in ("While", "If"):
            self.check_uses(n.children[0], "the condition")
            for c in n.children[1:]:
                self.walk(c)

        elif k == "Block":
            self.push("block")
            for c in n.children:
                self.walk(c)
            self.pop()

        elif k in ("Type", "Empty"):
            pass

        else:
            for c in n.children:
                self.walk(c)


def generate_semantic(syntax, source):
    root = find_root(syntax)
    if root is None:
        raise ValueError("could not find the syntax tree")
    s = Semantic(source)
    s.walk(root)
    return {"steps": s.steps, "issues": s.issues}