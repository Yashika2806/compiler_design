"""
Phase 2 - Syntax analysis for the C family (C, C++).

A hand-written recursive-descent parser with precedence climbing for
expressions. It consumes the token list from Phase 1 and builds a syntax tree
(AST). While it works it records EVENTS so the frontend can replay the parse:

  enter    - the parser starts trying a grammar rule (no tree change)
  match    - a token is consumed
  reduce   - a rule is complete: a tree node is built from its children
  error    - a syntax error is detected
  recover  - panic-mode recovery skipped tokens and left an Error node

Nodes appear in the tree when they are reduced (children first), exactly like
a bottom-up parser builds its tree.

DECLARATIONS understood (each gets its own node name in the tree):
  VarDecl x            plain variable            int x;  int x = 5;
  ArrayDecl a[10]      array (1D / 2D / N-D)     int a[10];  int m[3][3];  int a[] = {1,2,3};  char s[] = "hi";
  ArrayDecl p[4]       array of pointers         int *p[4];   (also: array of function pointers)
  PointerDecl p        pointer / pointer-to-pointer   int *p;  int **q;
  RefDecl r            reference (C++)           int &r = x;
  ObjectDecl o         constructor call (C++)    Point p(1, 2);
  FuncPtrDecl fp       pointer to a function     int (*fp)(int, int);
  PtrArrDecl p         pointer to an array       int (*p)[10];
  BitFieldDecl b:3     bit-field in a struct     unsigned b : 3;
  StructDef / Union    struct, union, class (C++)
  EnumDef              enum with Enumerator constants
  Typedef              typedef of any of the above, of arrays and of function pointers
  several declarators in one line:  int a, b[5], *c;
Also: functions, parameters (arrays, pointers, function pointers), prototypes, initializer lists,
the usual statements, the full C expression grammar, casts and sizeof, C++ classes.

Not yet supported: inheritance, templates, namespaces, new/delete, exceptions, goto,
scoped enums (enum class), designated initializers ({.x = 1}).
"""

import time
from contextlib import contextmanager

from .syntax_tree import Node

# ------------------------------------------------------------ operator tables
PREC_LEVELS = [
    ("LogicalOr", ["||"]), ("LogicalAnd", ["&&"]), ("BitwiseOr", ["|"]), ("BitwiseXor", ["^"]),
    ("BitwiseAnd", ["&"]), ("Equality", ["==", "!="]), ("Relational", ["<", ">", "<=", ">="]),
    ("Shift", ["<<", ">>"]), ("Additive", ["+", "-"]), ("Multiplicative", ["*", "/", "%"]),
]
BIN_PREC: dict = {}
BIN_LEVEL: dict = {}
for _i, (_name, _ops) in enumerate(PREC_LEVELS, start=1):
    for _op in _ops:
        BIN_PREC[_op] = _i
        BIN_LEVEL[_op] = _name

ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%=", "<<=", ">>=", "&=", "|=", "^="}
PREFIX_OPS = {"+", "-", "!", "~", "*", "&", "++", "--"}
ALT_OPS = {"and": "&&", "or": "||", "not": "!", "xor": "^", "bitand": "&", "bitor": "|",
           "compl": "~", "and_eq": "&=", "or_eq": "|=", "xor_eq": "^=", "not_eq": "!="}

C_TYPE_SPECS = {"void", "char", "short", "int", "long", "float", "double", "signed", "unsigned", "_Bool"}
CPP_TYPE_SPECS = (C_TYPE_SPECS - {"_Bool"}) | {"bool", "auto", "wchar_t"}
C_QUALS = {"const", "volatile", "static", "extern", "register", "inline", "auto"}
CPP_QUALS = {"const", "volatile", "static", "extern", "register", "inline", "constexpr"}
C_TYPENAMES = {"size_t", "FILE"}
CPP_TYPENAMES = {"size_t", "FILE", "string"}

UNSUPPORTED = {"template", "namespace", "try", "catch",
               "throw", "new", "delete", "goto", "virtual", "friend", "operator", "typename"}
STATEMENT_STARTERS = {"if", "while", "do", "for", "return", "break", "continue", "switch", "case", "default"}

# ------------------------------------------------------------ grammar text
EXPR_ROOT = "Expr → Assignment ( ',' Assignment )*"
RULES = {
    "Program": "Program → ( Preprocessor | UsingDecl | FunctionDef | Declaration )* EOF",
    "Preprocessor": "Preprocessor → '#' directive   (handled before parsing)",
    "UsingDecl": "UsingDecl → 'using' 'namespace' Identifier ';'",
    "ExternalDecl": "ExternalDecl → FunctionDef | FunctionDecl | Declaration",
    "Type": "TypeSpec → ( qualifier | basic-type | ( 'struct' | 'union' | 'enum' ) Identifier )+",
    "FunctionDef": "FunctionDef → TypeSpec Declarator '(' ParamList ')' Block",
    "FunctionDecl": "FunctionDecl → TypeSpec Declarator '(' ParamList ')' ';'",
    "Params": "ParamList → ε | 'void' | Param ( ',' Param )* ( ',' '...' )?",
    "Param": "Param → TypeSpec Declarator? ( '=' Assignment )?",
    "Declaration": "Declaration → TypeSpec InitDeclarator ( ',' InitDeclarator )* ';'",
    "VarDecl": "VarDecl → ( '*' | '&' )* Identifier ( '=' Initializer )?",
    "ArrayDecl": "ArrayDecl → '*'* Identifier ( '[' ConstExpr? ']' )+ ( '=' ( InitList | Assignment ) )?",
    "PointerDecl": "PointerDecl → '*'+ Identifier ( '=' Initializer )?",
    "RefDecl": "RefDecl → '&' Identifier '=' Initializer   (C++)",
    "ObjectDecl": "ObjectDecl → Identifier '(' ArgList ')'   (C++ constructor call)",
    "FuncPtrDecl": "FuncPtrDecl → TypeSpec '*'* '(' '*'+ Identifier ')' '(' ParamList ')' ( '=' Assignment )? ';'",
    "PtrArrDecl": "PtrArrDecl → TypeSpec '*'* '(' '*'+ Identifier ')' ( '[' ConstExpr ']' )+ ( '=' Assignment )? ';'",
    "BitFieldDecl": "BitFieldDecl → TypeSpec Identifier ':' ConstExpr",
    "InitList": "InitList → '{' Initializer ( ',' Initializer )* ','? '}'",
    "Block": "Block → '{' Statement* '}'",
    "Statement": "Statement → Block | If | While | DoWhile | For | Switch | Return | Break | Continue | Declaration | ExprStmt | ';'",
    "If": "IfStmt → 'if' '(' Expr ')' Statement ( 'else' Statement )?",
    "While": "WhileStmt → 'while' '(' Expr ')' Statement",
    "DoWhile": "DoWhileStmt → 'do' Statement 'while' '(' Expr ')' ';'",
    "For": "ForStmt → 'for' '(' ( Declaration | Expr? ';' ) Expr? ';' Expr? ')' Statement",
    "Switch": "SwitchStmt → 'switch' '(' Expr ')' '{' ( Case | Default )* '}'",
    "Case": "Case → 'case' ConstExpr ':' Statement*",
    "Default": "Default → 'default' ':' Statement*",
    "Return": "ReturnStmt → 'return' Expr? ';'",
    "Break": "BreakStmt → 'break' ';'",
    "Continue": "ContinueStmt → 'continue' ';'",
    "ExprStmt": "ExprStmt → Expr ';'",
    "Empty": "EmptyStmt → ';'   (also: a missing optional part → ε)",
    "Comma": "Expr → Assignment ( ',' Assignment )+",
    "Assign": "Assignment → Conditional AssignOp Assignment",
    "Ternary": "Conditional → LogicalOr '?' Expr ':' Conditional",
    "Unary": "Unary → ( '+' | '-' | '!' | '~' | '*' | '&' | '++' | '--' ) Unary",
    "Cast": "Cast → '(' TypeSpec '*'* ')' Unary",
    "SizeOf": "SizeOf → 'sizeof' ( '(' TypeSpec ')' | Unary )",
    "Postfix": "Postfix → Postfix ( '++' | '--' )",
    "Call": "Call → Postfix '(' ( Assignment ( ',' Assignment )* )? ')'",
    "Index": "Index → Postfix '[' Expr ']'",
    "Member": "Member → Postfix ( '.' | '->' ) Identifier",
    "Identifier": "Primary → Identifier",
    "QualifiedName": "Primary → Identifier ( '::' Identifier )+",
    "Literal": "Primary → Literal",
    "Paren": "Primary → '(' Expr ')'",
    "StructDef": "StructDef → ( 'struct' | 'union' | 'class' ) Identifier? '{' MemberDecl* '}' ( InitDeclarator ( ',' InitDeclarator )* )? ';'",
    "StructDecl": "StructDecl → ( 'struct' | 'union' | 'class' ) Identifier ';'",
    "EnumDef": "EnumDef → 'enum' Identifier? '{' Enumerator ( ',' Enumerator )* ','? '}' ( InitDeclarator ( ',' InitDeclarator )* )? ';'",
    "Enumerator": "Enumerator → Identifier ( '=' ConstExpr )?",
    "MemberDecl": "MemberDecl → AccessSpec | Constructor | Destructor | MethodDef | Declaration",
    "AccessSpec": "AccessSpec → ( 'public' | 'private' | 'protected' ) ':'",
    "Constructor": "Constructor → ClassName '(' ParamList ')' ( ':' MemberInit ( ',' MemberInit )* )? ( Block | ';' )",
    "Destructor": "Destructor → '~' ClassName '(' ')' ( Block | ';' )",
    "MemberInit": "MemberInit → Identifier '(' ( Assignment ( ',' Assignment )* )? ')'",
    "Typedef": "Typedef → 'typedef' ( TypeSpec | StructDef | EnumDef ) Declarator ';'",
    "Error": "(syntax error: tokens skipped)",
}

# name shown in the tree  <-  kind of declarator
DECL_PREFIX = {
    "variable": "VarDecl", "array": "ArrayDecl", "2D array": "ArrayDecl",
    "multi-dimensional array": "ArrayDecl", "pointer array": "ArrayDecl",
    "pointer": "PointerDecl", "pointer to pointer": "PointerDecl",
    "reference": "RefDecl", "object": "ObjectDecl",
    "function pointer": "FuncPtrDecl", "pointer to array": "PtrArrDecl", "bit-field": "BitFieldDecl",
}


def decl_kind_name(pointers, ref, dims, direct=False):
    """One rule that names what a declarator is (variable, array, pointer ...)."""
    if ref:
        return "reference"
    if dims and pointers:
        return "pointer array"
    if dims >= 3:
        return "multi-dimensional array"
    if dims == 2:
        return "2D array"
    if dims == 1:
        return "array"
    if pointers >= 2:
        return "pointer to pointer"
    if pointers == 1:
        return "pointer"
    if direct:
        return "object"
    return "variable"


def level_rule(op: str) -> str:
    name, i = BIN_LEVEL[op], BIN_PREC[op]
    lower = PREC_LEVELS[i][0] if i < len(PREC_LEVELS) else "Unary"
    ops = " | ".join(f"'{o}'" for o in PREC_LEVELS[i - 1][1])
    return f"{name} → {name} ( {ops} ) {lower}"


class ParseError(Exception):
    def __init__(self, message, tok):
        super().__init__(message)
        self.message = message
        self.tok = tok


def clip(text: str, n: int = 30) -> str:
    text = text.replace("\n", " ")
    return text if len(text) <= n else text[: n - 1] + "…"


def describe(tok) -> str:
    return {"KEYWORD": "keyword", "IDENTIFIER": "identifier", "INTEGER_LITERAL": "number",
            "FLOAT_LITERAL": "number", "STRING_LITERAL": "string", "CHAR_LITERAL": "character",
            "OPERATOR": "operator", "PUNCTUATOR": "symbol", "LITERAL": "literal"}.get(tok["type"], "token")


def tokdesc(tok) -> str:
    return "end of file" if tok["type"] == "EOF" else f"'{clip(tok['lexeme'], 24)}'"


def fmt_type(base: str, pointers: int = 0, ref: bool = False, dims=0) -> str:
    if isinstance(dims, (list, tuple)):
        tail = "".join(f"[{d}]" for d in dims)
    else:
        tail = "[]" * dims
    return base + "*" * pointers + ("&" if ref else "") + tail


def size_text(node) -> str:
    """Text of an array size expression:  10,  N,  2*5 ..."""
    k = node.kind
    if k == "Literal":
        return str(node.attrs.get("text", ""))
    if k in ("Identifier", "QualifiedName"):
        return str(node.attrs.get("name", ""))
    if k == "Binary" and len(node.children) == 2:
        return size_text(node.children[0]) + str(node.attrs.get("op", "")) + size_text(node.children[1])
    if k == "Unary" and len(node.children) == 1:
        return str(node.attrs.get("op", "")) + size_text(node.children[0])
    return node.label


# ------------------------------------------------------------------- parser
class CFamilyParser:
    def __init__(self, lang, lex_tokens):
        self.lang = lang
        self.cpp = lang.id == "cpp"
        self.all = lex_tokens
        self.toks = [t for t in lex_tokens if t["type"] not in ("ERROR", "PREPROCESSOR")]
        self.directives = [t for t in lex_tokens if t["type"] == "PREPROCESSOR"]
        self.skipped_lex_errors = sum(1 for t in lex_tokens if t["type"] == "ERROR")
        self.d = 0
        self.p = 0
        self.last_idx = -1
        self.eof_consumed = False
        self.nodes: list[Node] = []
        self.events: list[dict] = []
        self.issues: list[dict] = []
        self.stack: list[str] = []
        self.type_specs = CPP_TYPE_SPECS if self.cpp else C_TYPE_SPECS
        self.quals = CPP_QUALS if self.cpp else C_QUALS
        self.typenames = set(CPP_TYPENAMES if self.cpp else C_TYPENAMES)   # grows with typedefs / classes
        self.struct_tags: set = set()
        self.enum_values: dict = {}        # enumerator name -> value (for constant folding)

    # ---- token helpers ---------------------------------------------------
    def cur(self):
        return self.toks[self.p]

    def peek(self, k=1):
        return self.toks[min(self.p + k, len(self.toks) - 1)]

    def cur_idx(self):
        return self.toks[self.p]["index"]

    def at_eof(self):
        return self.cur()["type"] == "EOF"

    @staticmethod
    def canon(tok):
        if tok["type"] == "OPERATOR" and tok["lexeme"] in ALT_OPS:
            return ALT_OPS[tok["lexeme"]]
        return tok["lexeme"]

    def is_op(self, lex, tok=None):
        t = tok or self.cur()
        return t["type"] in ("OPERATOR", "PUNCTUATOR") and self.canon(t) == lex

    def is_kw(self, lex, tok=None):
        t = tok or self.cur()
        return t["type"] == "KEYWORD" and t["lexeme"] == lex

    def aggregate_kws(self):
        """Keywords that start a struct-like type."""
        return ("struct", "union", "class") if self.cpp else ("struct", "union")

    # ---- events ---------------------------------------------------------
    def next_pos(self):
        if self.eof_consumed:
            return self.toks[-1]["index"] + 1
        return self.toks[self.p]["index"]

    def event(self, kind, rule, message, node=None):
        self.events.append({"index": len(self.events), "kind": kind, "rule": rule, "message": message,
                            "token_pos": self.next_pos(), "node": node, "depth": len(self.stack)})

    @contextmanager
    def rule(self, text, message):
        self.event("enter", text, message)
        self.stack.append(text)
        try:
            yield
        finally:
            self.stack.pop()

    def cur_rule(self):
        return self.stack[-1] if self.stack else ""

    def advance(self, rule=None, message=None):
        tok = self.cur()
        if tok["type"] != "EOF":
            self.p += 1
            self.last_idx = tok["index"]
        self.event("match", rule or self.cur_rule(), message or
                   f"Consume the {describe(tok)} {tokdesc(tok)}; the rule expects it here.")
        return tok

    def skip(self):
        tok = self.cur()
        if tok["type"] != "EOF":
            self.p += 1
            self.last_idx = tok["index"]

    def expect_op(self, lex, rule=None, message=None):
        if self.is_op(lex):
            return self.advance(rule, message)
        raise ParseError(f"expected '{lex}' but found {tokdesc(self.cur())}", self.cur())

    def expect_kw(self, lex, rule=None, message=None):
        if self.is_kw(lex):
            return self.advance(rule, message)
        raise ParseError(f"expected '{lex}' but found {tokdesc(self.cur())}", self.cur())

    def expect_ident(self, what="an identifier", rule=None, message=None):
        if self.cur()["type"] == "IDENTIFIER":
            return self.advance(rule, message)
        raise ParseError(f"expected {what} but found {tokdesc(self.cur())}", self.cur())

    # ---- node creation -----------------------------------------------------
    def make(self, kind, label, children, attrs, start, message, rule=None, event_kind="reduce", end=None):
        first = self.all[start] if start is not None and 0 <= start < len(self.all) else self.cur()
        tok_end = self.last_idx if end is None else end
        node = Node(id=len(self.nodes), kind=kind, label=label, attrs=attrs or {}, children=list(children),
                    line=first["line"], col=first["col"], tok_start=start if start is not None else 0,
                    tok_end=max(tok_end, (start if start is not None else 0) - 1), step=len(self.events))
        for c in node.children:
            c.parent = node
        self.nodes.append(node)
        self.event(event_kind, rule or RULES.get(kind, kind), message, node=node.id)
        return node

    def take_directives(self, container):
        """Preprocessor lines are handled before parsing; we only record them as nodes."""
        while self.d < len(self.directives) and self.directives[self.d]["index"] < self.cur_idx():
            t = self.directives[self.d]
            self.d += 1
            container.append(self.make(
                "Preprocessor", "Preprocessor " + clip(t["lexeme"], 28), [], {"directive": t["subtype"], "text": t["lexeme"]},
                t["index"], "The preprocessor handles this line before parsing, so it is only recorded here.", end=t["index"]))

    # ---- errors ----------------------------------------------------------------
    def report(self, err: ParseError):
        tok = err.tok
        self.issues.append({"severity": "error", "line": tok["line"], "col": tok["col"], "message": err.message,
                            "token_index": tok["index"], "step": len(self.events)})
        self.event("error", self.cur_rule(), f"Syntax error: {err.message}")

    def soft_error(self, message, tok):
        self.report(ParseError(message, tok))

    def starts_statement(self, tok):
        if tok["type"] == "KEYWORD" and (tok["lexeme"] in STATEMENT_STARTERS or tok["lexeme"] in self.type_specs
                                         or tok["lexeme"] in self.quals
                                         or tok["lexeme"] in ("struct", "union", "enum", "typedef")):
            return True
        return False

    def recover(self, err: ParseError, start_p: int, scope: str):
        self.report(err)
        start_idx = self.toks[start_p]["index"]
        skipped = []
        depth = 0   # a '{ ... }' met while skipping is skipped as one balanced block
        while not self.at_eof():
            t = self.cur()
            if self.is_op("{"):
                depth += 1
                skipped.append(t); self.skip()
                continue
            if self.is_op("}"):
                if depth > 0:
                    depth -= 1
                    skipped.append(t); self.skip()
                    if depth == 0:
                        break
                    continue
                if scope == "top":
                    skipped.append(t); self.skip()
                break
            if depth > 0:
                skipped.append(t); self.skip()
                continue
            if self.is_op(";"):
                skipped.append(t); self.skip(); break
            if scope == "statement" and self.starts_statement(t) and (skipped or self.p > start_p):
                break
            if scope == "top" and (t["type"] == "KEYWORD" and (t["lexeme"] in self.type_specs)) and (skipped or self.p > start_p):
                break
            skipped.append(t); self.skip()
        if self.p == start_p and not self.at_eof():
            skipped.append(self.cur()); self.skip()
        if skipped:
            preview = " ".join(clip(s["lexeme"], 12) for s in skipped[:6]) + (" …" if len(skipped) > 6 else "")
            msg = (f"Panic-mode recovery: skipped {len(skipped)} token(s) ({preview}) until a synchronizing "
                   f"token (';' or the end of a '{{ }}' block), then parsing continues.")
        else:
            msg = "Panic-mode recovery: the next token already starts a new statement, so nothing is skipped."
        return self.make("Error", "SyntaxError", [], {"message": err.message}, start_idx, msg,
                         event_kind="recover")

    # ---- constant values (for enum constants) --------------------------------------
    def const_value(self, node):
        """Whole-number value of a constant expression, or None when it cannot be known here."""
        k = node.kind
        if k == "Literal":
            lt = node.attrs.get("literal_type")
            if lt == "int":
                try:
                    return int(str(node.attrs.get("value", "")))
                except ValueError:
                    return None
            if lt == "char":
                txt = str(node.attrs.get("value", ""))
                return ord(txt[0]) if len(txt) == 1 else None
            return None
        if k == "Identifier":
            return self.enum_values.get(node.attrs.get("name"))
        if k == "Unary" and len(node.children) == 1:
            v = self.const_value(node.children[0])
            op = node.attrs.get("op")
            if v is None:
                return None
            return {"-": -v, "+": v, "~": ~v}.get(op)
        if k == "Binary" and len(node.children) == 2:
            a, b = self.const_value(node.children[0]), self.const_value(node.children[1])
            if a is None or b is None:
                return None
            op = node.attrs.get("op")
            try:
                if op == "+": return a + b
                if op == "-": return a - b
                if op == "*": return a * b
                if op == "/" and b != 0: return int(a / b)
                if op == "%" and b != 0: return a % b
                if op == "<<" and 0 <= b < 32: return a << b
                if op == ">>" and 0 <= b < 32: return a >> b
                if op == "|": return a | b
                if op == "&": return a & b
            except (ValueError, OverflowError):
                return None
        return None

    # ---- types ---------------------------------------------------------------------
    def typename_len(self, k=0):
        """Length (in tokens) of a type name made of an identifier: 'string' or 'std::string'."""
        t = self.peek(k)
        if t["type"] != "IDENTIFIER":
            return 0
        if t["lexeme"] in self.typenames and not self.is_op("(", self.peek(k + 1)):
            return 1
        if (self.cpp and t["lexeme"] == "std" and self.is_op("::", self.peek(k + 1))
                and self.peek(k + 2)["type"] == "IDENTIFIER" and self.peek(k + 2)["lexeme"] in self.typenames):
            return 3
        return 0

    def is_tagged_type_kw(self, tok):
        """struct / union / enum (and class in C++) used as a type name."""
        return tok["type"] == "KEYWORD" and (tok["lexeme"] in ("struct", "union", "enum")
                                             or (self.cpp and tok["lexeme"] == "class"))

    def is_type_start(self, k=0):
        t = self.peek(k)
        if t["type"] == "KEYWORD" and (t["lexeme"] in self.type_specs or t["lexeme"] in self.quals):
            return True
        if self.is_tagged_type_kw(t):
            return True
        return self.typename_len(k) > 0

    def parse_type(self):
        start = self.cur_idx()
        quals, specs = [], []
        with self.rule(RULES["Type"], "Read the type: qualifiers (const, static…) and basic type words (int, char…)."):
            while True:
                t = self.cur()
                if self.cpp and self.is_kw("enum") and self.is_kw("class", self.peek()):
                    raise ParseError("scoped enums (enum class) are not supported in this teaching subset yet", t)
                if t["type"] == "KEYWORD" and t["lexeme"] in self.quals and not (t["lexeme"] == "auto" and self.cpp):
                    quals.append(t["lexeme"])
                    self.advance(message=f"Qualifier '{t['lexeme']}' is part of the type.")
                elif t["type"] == "KEYWORD" and t["lexeme"] in self.type_specs:
                    specs.append(t["lexeme"])
                    self.advance(message=f"Basic type word '{t['lexeme']}'.")
                elif not specs and self.is_tagged_type_kw(t) and self.peek()["type"] == "IDENTIFIER":
                    kwd = t["lexeme"]
                    self.advance(message=f"Keyword '{kwd}' names a user-defined type.")
                    tag = self.advance(message="The name of that type.")["lexeme"]
                    specs.append(tag if self.cpp else f"{kwd} {tag}")
                elif not specs and self.typename_len() > 0:
                    n = self.typename_len()
                    name = "".join(self.cur()["lexeme"] if i == 0 else self.peek(i)["lexeme"] for i in range(n))
                    for _ in range(n):
                        self.advance(message="A known library type name.")
                    specs.append(name)
                else:
                    break
            if not specs:
                raise ParseError(f"expected a type name but found {tokdesc(self.cur())}", self.cur())
            base = " ".join(specs)
            shown = " ".join(quals + [base])
            node = self.make("Type", f"Type {shown}", [], {"type": base, "quals": quals}, start,
                             f"The type is '{shown}'.")
        return node, base, quals

    def parse_ptr_ref(self):
        ptr, ref = 0, False
        while self.is_op("*"):
            self.advance(message="'*' makes this a pointer declarator.")
            ptr += 1
            while self.is_kw("const") or self.is_kw("volatile"):
                self.advance(message="Qualifier applied to the pointer.")
        if self.cpp and self.is_op("&"):
            self.advance(message="'&' makes this a reference declarator (C++).")
            ref = True
        return ptr, ref

    # ---- declarations ---------------------------------------------------------
    def parse_external(self):
        if self.cpp and self.is_kw("using"):
            return self.parse_using()
        t = self.cur()
        if t["type"] == "KEYWORD" and t["lexeme"] in UNSUPPORTED:
            raise ParseError(f"'{t['lexeme']}' is not supported in this teaching subset yet", t)
        if self.cpp and t["type"] == "IDENTIFIER" and t["lexeme"] in self.typenames and self.is_op("::", self.peek()):
            p2, p3 = self.peek(2), self.peek(3)
            if p2["type"] == "IDENTIFIER" and p2["lexeme"] == t["lexeme"] and self.is_op("(", p3):
                with self.rule(RULES["ExternalDecl"], "A constructor defined outside its class."):
                    return self.parse_constructor(t["lexeme"])
            if self.is_op("~", p2) and p3["type"] == "IDENTIFIER" and p3["lexeme"] == t["lexeme"]:
                with self.rule(RULES["ExternalDecl"], "A destructor defined outside its class."):
                    return self.parse_destructor(t["lexeme"])
        with self.rule(RULES["ExternalDecl"], "A top-level item: a function or a global declaration."):
            return self.parse_decl_or_function(top=True)

    def parse_using(self):
        start = self.cur_idx()
        with self.rule(RULES["UsingDecl"], "A using-directive."):
            self.advance(message="Keyword 'using'.")
            self.expect_kw("namespace")
            name = self.expect_ident("a namespace name")
            self.expect_op(";")
            return self.make("UsingDecl", f"using namespace {name['lexeme']}", [], {"namespace": name["lexeme"]},
                             start, f"Names from '{name['lexeme']}' can now be used without a prefix.")

    def parse_decl_or_function(self, top, member_of=None):
        start = self.cur_idx()
        if self.is_kw("typedef"):
            return self.parse_typedef()
        if self.is_struct_def():
            return self.parse_struct_def()
        if self.is_enum_def():
            return self.parse_enum_def()
        if self.cur()["type"] == "KEYWORD" and self.cur()["lexeme"] in self.aggregate_kws() \
                and self.peek()["type"] == "IDENTIFIER" and self.is_op(";", self.peek(2)):
            kwd = self.advance(message="A forward declaration of a type.")["lexeme"]
            tag = self.advance(message="The name being announced.")["lexeme"]
            self.advance(message="';' ends the forward declaration.")
            return self.make("StructDecl", f"StructDecl {tag}", [], {"tag": tag, "keyword": kwd}, start,
                             f"'{tag}' is announced; its members are defined later.")
        type_node, base, quals = self.parse_type()
        dstart = self.cur_idx()
        ptr, ref = self.parse_ptr_ref()
        if self.is_op("(") and self.is_op("*", self.peek()):
            return self.parse_paren_declaration(start, type_node, base, ptr, dstart)
        name_tok = self.expect_ident("a name to declare", message="The name being declared.")
        while self.cpp and top and self.is_op("::") and self.peek()["type"] == "IDENTIFIER":
            self.advance(message="'::' → the function belongs to a class (defined outside the class body).")
            nxt = self.advance(message="The member name.")
            name_tok = dict(nxt, lexeme=name_tok["lexeme"] + "::" + nxt["lexeme"])
        # C++:  Point p(1, 2);   is a variable with constructor arguments, not a function prototype
        is_call_init = (self.cpp and member_of is None and self.is_op("(") and not self.is_op(")", self.peek())
                        and not self.is_type_start(1) and not self.is_op("...", self.peek()))
        if self.is_op("(") and (top or member_of is not None) and not is_call_init:
            if member_of is not None and not self.cpp:
                raise ParseError("a C struct cannot contain functions (use a C++ class for member functions)", self.cur())
            return self.parse_function_rest(start, type_node, base, ptr, ref, name_tok)
        allow_ctor = self.cpp and member_of is None
        allow_bits = member_of is not None
        decls = [self.finish_var_declarator(dstart, name_tok, base, quals, ptr, ref, allow_ctor, allow_bits)]
        while self.is_op(","):
            self.advance(message="',' → another variable of the same type follows.")
            decls.append(self.parse_init_declarator(base, quals, allow_ctor, allow_bits))
        self.expect_op(";")
        names = ", ".join(d.attrs["name"] for d in decls)
        return self.make("Declaration", "Declaration", [type_node] + decls, {"type": base, "names": [d.attrs["name"] for d in decls]},
                         start, f"Declaration of {names} with type '{base}'.")

    def parse_init_declarator(self, base, quals, allow_ctor=False, allow_bits=False):
        dstart = self.cur_idx()
        ptr, ref = self.parse_ptr_ref()
        if self.is_op("(") and self.is_op("*", self.peek()):
            raise ParseError("a function pointer must be declared on its own, not in a comma list", self.cur())
        name_tok = self.expect_ident("a variable name", message="The name being declared.")
        return self.finish_var_declarator(dstart, name_tok, base, quals, ptr, ref, allow_ctor, allow_bits)

    def parse_dims(self):
        """Read  [ size ] [ size ] ...  Returns (size nodes, size texts). An empty [] gives the text ''."""
        size_nodes, dim_sizes = [], []
        while self.is_op("["):
            self.advance(message="'[' starts an array dimension.")
            if self.is_op("]"):
                dim_sizes.append("")
            else:
                sz = self.parse_expr_root("Parse the array size.")
                size_nodes.append(sz)
                dim_sizes.append(size_text(sz))
            self.expect_op("]")
        return size_nodes, dim_sizes

    def finish_var_declarator(self, dstart, name_tok, base, quals, ptr, ref, allow_ctor=False, allow_bits=False):
        name = name_tok["lexeme"]
        with self.rule(RULES["VarDecl"], f"Finish the declarator for '{name}': array sizes and an optional initial value."):
            size_nodes, dim_sizes = self.parse_dims()
            dims = len(dim_sizes)
            children = list(size_nodes)                      # the size expressions come first ...
            bits_node = None
            if allow_bits and self.is_op(":"):
                self.advance(message="':' → a bit-field: the next number says how many bits it uses.")
                bits_node = self.parse_conditional()
                children.append(bits_node)
            n_sizes = len(children)
            has_init, direct, ctor_args, init_kind = False, False, 0, "none"
            if allow_ctor and self.is_op("("):
                self.advance(message="'(' → constructor arguments (direct initialization).")
                has_init, direct, init_kind = True, True, "constructor"
                if not self.is_op(")"):
                    while True:
                        children.append(self.parse_assignment())
                        ctor_args += 1
                        if self.is_op(","):
                            self.advance(message="',' separates the arguments.")
                        else:
                            break
                self.expect_op(")")
            elif self.is_op("="):
                self.advance(message="'=' → an initial value follows.")
                has_init = True
                if self.is_op("{"):
                    children.append(self.parse_init_list())  # ... then the initial value(s)
                    init_kind = "list"
                else:
                    children.append(self.parse_assignment())
                    init_kind = "value"
            kind_name = "bit-field" if bits_node is not None else decl_kind_name(ptr, ref, dims, direct)
            prefix = DECL_PREFIX[kind_name]
            ty = fmt_type(base, ptr, ref, dim_sizes)
            shown = "".join(f"[{d}]" for d in dim_sizes)
            if bits_node is not None:
                shown += ":" + size_text(bits_node)
            what = kind_name[0].upper() + kind_name[1:]
            return self.make("VarDecl", f"{prefix} {name}{shown}", children,
                             {"name": name, "type": base, "quals": quals, "pointers": ptr, "ref": ref,
                              "dims": dims, "dim_sizes": dim_sizes, "size_exprs": n_sizes,
                              "decl_kind": kind_name, "has_init": has_init, "init_kind": init_kind,
                              "direct_init": direct, "ctor_args": ctor_args, "type_display": ty,
                              "bits": size_text(bits_node) if bits_node is not None else ""},
                             dstart, f"{what} '{name}' of type '{ty}'" + (" with an initial value." if has_init else "."),
                             rule=RULES[prefix])

    # ---- declarators in parentheses:  int (*fp)(int, int);   int (*p)[10];   int (*ops[3])(int); -------
    def parse_paren_declarator(self, base, ptr, allow_unnamed=False):
        self.expect_op("(", message="'(' → a declarator in parentheses, such as (*name).")
        inner = 0
        while self.is_op("*"):
            self.advance(message="'*' → pointer.")
            inner += 1
        name = ""
        if self.cur()["type"] == "IDENTIFIER":
            name = self.advance(message="The name being declared.")["lexeme"]
        elif not allow_unnamed:
            raise ParseError(f"expected a name inside the parentheses but found {tokdesc(self.cur())}", self.cur())
        in_sizes, in_dims = self.parse_dims()          # (*ops[3])(...) : an array of function pointers
        self.expect_op(")")
        stars = "*" * inner + "".join(f"[{d}]" for d in in_dims)
        ret = fmt_type(base, ptr)
        if self.is_op("("):
            self.advance(message="'(' → the pointer points to a function; its parameter list follows.")
            with self.rule(RULES["Params"], "Parse the parameter list of the function type."):
                params = self.parse_param_list()
            self.expect_op(")")
            ptypes = ", ".join(c.attrs.get("type_display", "?") for c in params.children)
            return {"name": name, "kind": "function pointer", "inner": inner, "params": params,
                    "in_sizes": in_sizes, "in_dims": in_dims, "tail_sizes": [], "tail_dims": [],
                    "type_display": f"{ret} ({stars})({ptypes})"}
        if self.is_op("[") and not in_dims:
            tail_sizes, tail_dims = self.parse_dims()
            return {"name": name, "kind": "pointer to array", "inner": inner, "params": None,
                    "in_sizes": [], "in_dims": [], "tail_sizes": tail_sizes, "tail_dims": tail_dims,
                    "type_display": f"{ret} ({stars})" + "".join(f"[{d}]" for d in tail_dims)}
        raise ParseError(f"expected '(' or '[' after the parenthesised declarator but found {tokdesc(self.cur())}", self.cur())

    def parse_paren_declaration(self, start, type_node, base, ptr, dstart):
        with self.rule(RULES["FuncPtrDecl"], "A declarator in parentheses: a pointer to a function or to an array."):
            info = self.parse_paren_declarator(base, ptr)
            name = info["name"]
            children = list(info["in_sizes"]) + list(info["tail_sizes"])
            n_sizes = len(children)
            if info["params"] is not None:
                children.append(info["params"])
            has_init = False
            if self.is_op("="):
                self.advance(message="'=' → an initial value follows.")
                has_init = True
                children.append(self.parse_assignment())
            kind_name = info["kind"]
            if kind_name == "function pointer" and info["in_dims"]:
                kind_name = "pointer array"                  # an array of function pointers
            prefix = DECL_PREFIX[kind_name]
            is_arr = kind_name == "pointer array"
            dims = len(info["in_dims"]) if is_arr else 0
            shown = "".join(f"[{d}]" for d in info["in_dims"]) if is_arr else ""
            node = self.make("VarDecl", f"{prefix} {name}{shown}", children,
                             {"name": name, "type": base, "quals": [], "pointers": ptr + info["inner"], "ref": False,
                              "dims": dims, "dim_sizes": list(info["in_dims"]) if is_arr else [],
                              "size_exprs": n_sizes, "decl_kind": kind_name, "has_init": has_init,
                              "init_kind": "value" if has_init else "none", "direct_init": False, "ctor_args": 0,
                              "type_display": info["type_display"], "bits": "",
                              "pointee_dims": list(info["tail_dims"]),
                              "param_count": info["params"].attrs["count"] if info["params"] is not None else 0},
                             dstart, f"{kind_name[0].upper() + kind_name[1:]} '{name}' of type '{info['type_display']}'.",
                             rule=RULES[prefix])
            self.expect_op(";")
            return self.make("Declaration", "Declaration", [type_node, node], {"type": base, "names": [name]},
                             start, f"Declaration of {name} with type '{info['type_display']}'.")

    # ---- struct / union / class / enum / typedef -------------------------------------
    def is_struct_def(self):
        t = self.cur()
        if not (t["type"] == "KEYWORD" and t["lexeme"] in self.aggregate_kws()):
            return False
        n1, n2 = self.peek(1), self.peek(2)
        if self.is_op("{", n1):
            return True
        return n1["type"] == "IDENTIFIER" and (self.is_op("{", n2) or self.is_op(":", n2))

    def is_enum_def(self):
        if not self.is_kw("enum"):
            return False
        n1, n2 = self.peek(1), self.peek(2)
        return self.is_op("{", n1) or (n1["type"] == "IDENTIFIER" and self.is_op("{", n2))

    def parse_struct_core(self, allow_semi=True):
        """'struct Name { members }' up to and including the closing brace. Returns (node, tag)."""
        start = self.cur_idx()
        kw = self.cur()["lexeme"]
        with self.rule(RULES["StructDef"], f"A {kw} definition: its name, then the members between braces."):
            self.advance(message=f"Keyword '{kw}'.")
            tag = ""
            if self.cur()["type"] == "IDENTIFIER":
                tag = self.advance(message="The name of the type being defined.")["lexeme"]
                if self.cpp:
                    self.typenames.add(tag)
                else:
                    self.struct_tags.add(tag)
            if self.is_op(":"):
                raise ParseError("inheritance is not supported in this teaching subset yet", self.cur())
            self.expect_op("{", message="'{' opens the member list.")
            members: list = []
            state = {"access": "private" if kw == "class" else "public"}
            while not self.is_op("}") and not self.at_eof():
                self.take_directives(members)
                if self.is_op("}") or self.at_eof():
                    break
                sp = self.p
                try:
                    members.append(self.parse_member(tag, state))
                except ParseError as e:
                    members.append(self.recover(e, sp, "statement"))
            if self.at_eof():
                self.soft_error(f"expected '}}' but found end of file (the {kw} was never closed)", self.cur())
            else:
                self.advance(message="'}' closes the member list.")
            if allow_semi and self.is_op(";"):
                self.advance(message="';' ends the type definition.")
            fields = sum(len(m.attrs.get("names", [])) for m in members if m.kind == "Declaration")
            methods = sum(1 for m in members if m.kind in ("FunctionDef", "FunctionDecl"))
            name_txt = tag or "(anonymous)"
            node = self.make("StructDef", f"{kw.capitalize()} {name_txt}", members,
                             {"tag": tag, "keyword": kw, "fields": fields, "methods": methods}, start,
                             f"The type '{name_txt}' with {fields} field(s) and {methods} method(s).")
        return node, tag

    def parse_struct_def(self):
        start = self.cur_idx()
        kw = self.cur()["lexeme"]
        node, tag = self.parse_struct_core(allow_semi=True)
        if self.last_idx >= 0 and self.all[self.last_idx]["lexeme"] == ";":
            return node
        base = (tag if self.cpp else f"{kw} {tag}") if tag else f"{kw} (anonymous)"
        quals: list = []
        decls = [self.parse_init_declarator(base, quals)]
        while self.is_op(","):
            self.advance(message="',' → another variable of this type follows.")
            decls.append(self.parse_init_declarator(base, quals))
        self.expect_op(";")
        return self.make("Declaration", "Declaration", [node] + decls,
                         {"type": base, "names": [d.attrs["name"] for d in decls]}, start,
                         f"Variables declared together with the {kw} definition.")

    def parse_enumerator(self, next_value):
        start = self.cur_idx()
        with self.rule(RULES["Enumerator"], "One named constant of the enum."):
            name = self.expect_ident("a constant name", message="The name of the constant.")["lexeme"]
            kids, value, explicit = [], next_value, False
            if self.is_op("="):
                self.advance(message="'=' → this constant gets an explicit value.")
                expr = self.parse_conditional()
                kids.append(expr)
                explicit = True
                value = self.const_value(expr)
            if value is not None:
                self.enum_values[name] = value
            shown = f" = {value}" if value is not None else ""
            return self.make("Enumerator", f"Enumerator {name}{shown}", kids,
                             {"name": name, "value": value, "explicit": explicit}, start,
                             f"Constant '{name}'" + (f" with the value {value}." if value is not None else "."))

    def parse_enum_core(self, allow_semi=True):
        """'enum Name { A, B = 5, C }' Returns (node, tag)."""
        start = self.cur_idx()
        with self.rule(RULES["EnumDef"], "An enum definition: a name and a list of named whole-number constants."):
            self.advance(message="Keyword 'enum'.")
            tag = ""
            if self.cur()["type"] == "IDENTIFIER":
                tag = self.advance(message="The name of the enumeration.")["lexeme"]
                if self.cpp:
                    self.typenames.add(tag)
                else:
                    self.struct_tags.add(tag)
            self.expect_op("{", message="'{' opens the list of constants.")
            items, nxt = [], 0
            while not self.is_op("}") and not self.at_eof():
                item = self.parse_enumerator(nxt)
                items.append(item)
                val = item.attrs["value"]
                nxt = val + 1 if val is not None else None
                if self.is_op(","):
                    self.advance(message="',' separates the constants.")
                else:
                    break
            self.expect_op("}", message="'}' closes the list of constants.")
            if allow_semi and self.is_op(";"):
                self.advance(message="';' ends the enum definition.")
            name_txt = tag or "(anonymous)"
            node = self.make("EnumDef", f"Enum {name_txt}", items,
                             {"tag": tag, "count": len(items), "names": [i.attrs["name"] for i in items]}, start,
                             f"The enum '{name_txt}' with {len(items)} constant(s).")
        return node, tag

    def parse_enum_def(self):
        start = self.cur_idx()
        node, tag = self.parse_enum_core(allow_semi=True)
        if self.last_idx >= 0 and self.all[self.last_idx]["lexeme"] == ";":
            return node
        base = (tag if self.cpp else f"enum {tag}") if tag else "enum"
        quals: list = []
        decls = [self.parse_init_declarator(base, quals)]
        while self.is_op(","):
            self.advance(message="',' → another variable of this enum type follows.")
            decls.append(self.parse_init_declarator(base, quals))
        self.expect_op(";")
        return self.make("Declaration", "Declaration", [node] + decls,
                         {"type": base, "names": [d.attrs["name"] for d in decls]}, start,
                         "Variables declared together with the enum definition.")

    def parse_member(self, cls, state):
        t = self.cur()
        start = self.cur_idx()
        if self.cpp and t["type"] == "KEYWORD" and t["lexeme"] in ("public", "private", "protected") \
                and self.is_op(":", self.peek()):
            with self.rule(RULES["AccessSpec"], "An access label: who may use the members that follow."):
                self.advance(message=f"Access level '{t['lexeme']}'.")
                self.advance(message="':' ends the access label.")
                state["access"] = t["lexeme"]
                return self.make("AccessSpec", f"AccessSpec {t['lexeme']}", [], {"access": t["lexeme"]}, start,
                                 f"The members after this label are {t['lexeme']}.")
        with self.rule(RULES["MemberDecl"], "A member of the type: a field or (in C++) a method."):
            if self.cpp and cls and self.is_op("~") and self.peek()["type"] == "IDENTIFIER" and self.peek()["lexeme"] == cls:
                node = self.parse_destructor(cls)
            elif self.cpp and cls and t["type"] == "IDENTIFIER" and t["lexeme"] == cls and self.is_op("(", self.peek()):
                node = self.parse_constructor(cls)
            else:
                node = self.parse_decl_or_function(top=False, member_of=cls or "(anonymous)")
            node.attrs.setdefault("member_of", cls)
            node.attrs["access"] = state["access"]
            return node

    def parse_constructor(self, cls):
        start = self.cur_idx()
        with self.rule(RULES["Constructor"], "A constructor: it has the class name and no return type."):
            self.advance(message="The constructor name (same as the class).")
            if self.is_op("::") and self.peek()["type"] == "IDENTIFIER":
                self.advance(message="'::' → defined outside the class body.")
                self.advance(message="The constructor name again.")
            self.expect_op("(")
            with self.rule(RULES["Params"], "Parse the parameter list."):
                params = self.parse_param_list()
            self.expect_op(")")
            kids = [params]
            if self.is_op(":"):
                self.advance(message="':' starts the member initializer list.")
                while True:
                    kids.append(self.parse_member_init())
                    if self.is_op(","):
                        self.advance(message="',' → another member initializer follows.")
                    else:
                        break
            has_body = self.is_op("{")
            if has_body:
                kids.append(self.parse_block())
            else:
                self.expect_op(";", message="';' → declaration only, the body is defined elsewhere.")
            return self.make("Constructor", f"Constructor {cls}", kids,
                             {"class": cls, "name": cls, "param_count": params.attrs["count"], "has_body": has_body},
                             start, f"Constructor of '{cls}' with {params.attrs['count']} parameter(s).")

    def parse_member_init(self):
        start = self.cur_idx()
        with self.rule(RULES["MemberInit"], "Initialize one member before the constructor body runs."):
            name = self.expect_ident("a member name", message="The member being initialized.")["lexeme"]
            self.expect_op("(")
            args = []
            if not self.is_op(")"):
                while True:
                    args.append(self.parse_assignment())
                    if self.is_op(","):
                        self.advance(message="',' separates the values.")
                    else:
                        break
            self.expect_op(")")
            return self.make("MemberInit", f"MemberInit {name}", args, {"name": name}, start,
                             f"Member '{name}' starts with the given value.")

    def parse_destructor(self, cls):
        start = self.cur_idx()
        with self.rule(RULES["Destructor"], "A destructor: '~' and the class name."):
            if self.cur()["type"] == "IDENTIFIER" and self.is_op("::", self.peek()):
                self.advance(message="The class name.")
                self.advance(message="'::' → defined outside the class body.")
            self.expect_op("~", message="'~' marks a destructor.")
            self.advance(message="The class name.")
            self.expect_op("(")
            self.expect_op(")")
            has_body = self.is_op("{")
            kids = []
            if has_body:
                kids.append(self.parse_block())
            else:
                self.expect_op(";", message="';' → declaration only.")
            return self.make("Destructor", f"Destructor ~{cls}", kids, {"class": cls, "name": "~" + cls, "has_body": has_body},
                             start, f"Destructor of '{cls}'.")

    def parse_typedef(self):
        start = self.cur_idx()
        with self.rule(RULES["Typedef"], "A typedef gives a new name to an existing type."):
            self.advance(message="Keyword 'typedef'.")
            if self.is_struct_def():
                kw = self.cur()["lexeme"]
                inner, tag = self.parse_struct_core(allow_semi=False)
                base = (tag if self.cpp else f"{kw} {tag}") if tag else ""
            elif self.is_enum_def():
                inner, tag = self.parse_enum_core(allow_semi=False)
                base = (tag if self.cpp else f"enum {tag}") if tag else ""
            else:
                inner, base, _ = self.parse_type()
            ptr, ref = self.parse_ptr_ref()
            kids = [inner]
            dim_sizes, kind = [], "type"
            if self.is_op("(") and self.is_op("*", self.peek()):
                # typedef int (*Op)(int, int);
                info = self.parse_paren_declarator(base or "int", ptr)
                name = info["name"]
                kind = info["kind"]
                shown = info["type_display"]
                kids += list(info["in_sizes"]) + list(info["tail_sizes"])
                if info["params"] is not None:
                    kids.append(info["params"])
            else:
                alias = self.expect_ident("the new type name", message="The new name for the type.")
                name = alias["lexeme"]
                size_nodes, dim_sizes = self.parse_dims()      # typedef int Row[3];
                kids += size_nodes
                if dim_sizes:
                    kind = "array"
                shown = fmt_type(base or name, ptr, False, dim_sizes)
            self.expect_op(";")
            self.typenames.add(name)
            if not base:
                base = name
                inner.attrs["typedef_name"] = name
            return self.make("Typedef", f"Typedef {name}", kids,
                             {"name": name, "type": base, "pointers": ptr, "kind": kind,
                              "dim_sizes": dim_sizes, "alias_of": shown}, start,
                             f"'{name}' is now another name for '{shown}'.")

    def parse_init_list(self):
        start = self.cur_idx()
        with self.rule(RULES["InitList"], "A brace-enclosed list of initial values."):
            self.advance(message="'{' starts the initializer list.")
            items = []
            while not self.is_op("}") and not self.at_eof():
                items.append(self.parse_init_list() if self.is_op("{") else self.parse_assignment())
                if self.is_op(","):
                    self.advance(message="',' separates the values.")
                else:
                    break
            self.expect_op("}")
            return self.make("InitList", "InitList", items, {"count": len(items)}, start,
                             f"Initializer list with {len(items)} value(s).")

    def parse_function_rest(self, start, type_node, base, ptr, ref, name_tok):
        name = name_tok["lexeme"]
        ret = fmt_type(base, ptr, ref)
        self.expect_op("(", message="'(' after the name → this is a function.")
        with self.rule(RULES["Params"], "Parse the parameter list."):
            params = self.parse_param_list()
        self.expect_op(")")
        is_const = False
        if self.cpp and self.is_kw("const"):
            self.advance(message="'const' after the parameters: this method does not change the object.")
            is_const = True
        extra = {"const_method": is_const}
        if "::" in name:
            extra["member_of"] = name.rsplit("::", 1)[0]
        if self.is_op("{"):
            body = self.parse_block()
            return self.make("FunctionDef", f"FunctionDef {name}", [type_node, params, body],
                             {"name": name, "return_type": ret, "param_count": params.attrs["count"], **extra}, start,
                             f"Function '{name}' returning {ret} with {params.attrs['count']} parameter(s).")
        if self.is_op(";"):
            self.advance(message="';' → only a prototype, no body.")
            return self.make("FunctionDecl", f"FunctionDecl {name}", [type_node, params],
                             {"name": name, "return_type": ret, "param_count": params.attrs["count"], **extra}, start,
                             f"Prototype of '{name}'.")
        raise ParseError(f"expected '{{' or ';' after the parameter list but found {tokdesc(self.cur())}", self.cur())

    def parse_param_list(self):
        start = self.cur_idx()
        params, variadic, void_only = [], False, False
        if self.is_kw("void") and self.is_op(")", self.peek()):
            self.advance(message="'void' alone means: no parameters.")
            void_only = True
        elif not self.is_op(")"):
            while True:
                if self.is_op("..."):
                    self.advance(message="'...' → variable number of arguments.")
                    variadic = True
                    break
                params.append(self.parse_param())
                if self.is_op(","):
                    self.advance(message="',' → another parameter follows.")
                else:
                    break
        return self.make("Params", f"Params ({len(params)})", params,
                         {"count": len(params), "variadic": variadic, "void": void_only}, start,
                         f"Parameter list with {len(params)} parameter(s).")

    def parse_param(self):
        start = self.cur_idx()
        with self.rule(RULES["Param"], "One parameter: a type and (usually) a name."):
            type_node, base, quals = self.parse_type()
            ptr, ref = self.parse_ptr_ref()
            if self.is_op("(") and self.is_op("*", self.peek()):
                # a function-pointer parameter:  int (*callback)(int)
                info = self.parse_paren_declarator(base, ptr, allow_unnamed=True)
                name = info["name"]
                kids = [type_node] + list(info["in_sizes"]) + list(info["tail_sizes"])
                if info["params"] is not None:
                    kids.append(info["params"])
                return self.make("Param", f"Param {name or '(unnamed)'}", kids,
                                 {"name": name, "type": base, "quals": quals, "pointers": ptr + info["inner"],
                                  "ref": False, "dims": 0, "dim_sizes": [], "size_exprs": 0,
                                  "decl_kind": info["kind"], "has_default": False,
                                  "type_display": info["type_display"]}, start,
                                 f"Parameter '{name or '(unnamed)'}' of type '{info['type_display']}'.")
            name = ""
            if self.cur()["type"] == "IDENTIFIER":
                name = self.advance(message="The parameter name.")["lexeme"]
            size_nodes, dim_sizes = [], []
            while self.is_op("["):
                self.advance(message="'[' array parameter.")
                if self.is_op("]"):
                    dim_sizes.append("")
                else:
                    sz = self.parse_assignment()
                    size_nodes.append(sz)
                    dim_sizes.append(size_text(sz))
                self.expect_op("]")
            dims = len(dim_sizes)
            children = [type_node] + size_nodes
            has_default = False
            if self.is_op("="):
                self.advance(message="'=' → a default argument value follows.")
                children.append(self.parse_assignment())
                has_default = True
            ty = fmt_type(base, ptr, ref, dim_sizes)
            shown = "".join(f"[{d}]" for d in dim_sizes)
            return self.make("Param", f"Param {name or '(unnamed)'}{shown}", children,
                             {"name": name, "type": base, "quals": quals, "pointers": ptr, "ref": ref,
                              "dims": dims, "dim_sizes": dim_sizes, "size_exprs": len(size_nodes),
                              "decl_kind": decl_kind_name(ptr, ref, dims),
                              "has_default": has_default, "type_display": ty}, start,
                             f"Parameter '{name or '(unnamed)'}' of type '{ty}'.")

    # ---- statements ------------------------------------------------------------------
    def parse_block(self):
        start = self.cur_idx()
        with self.rule(RULES["Block"], "A block: '{', then statements, then '}'."):
            self.expect_op("{", message="'{' opens the block.")
            stmts = []
            while not self.is_op("}") and not self.at_eof():
                self.take_directives(stmts)
                if self.is_op("}") or self.at_eof():
                    break
                sp = self.p
                try:
                    stmts.append(self.parse_statement())
                except ParseError as e:
                    stmts.append(self.recover(e, sp, "statement"))
            self.take_directives(stmts)
            if self.at_eof():
                self.soft_error("expected '}' but found end of file (a block was never closed)", self.cur())
            else:
                self.advance(message="'}' closes the block.")
            return self.make("Block", "Block", stmts, {"count": len(stmts)}, start,
                             f"Block containing {len(stmts)} statement(s).")

    def parse_statement(self):
        t = self.cur()
        if t["type"] == "KEYWORD":
            lex = t["lexeme"]
            table = {"if": self.parse_if, "while": self.parse_while, "do": self.parse_do, "for": self.parse_for,
                     "return": self.parse_return, "break": self.parse_break, "continue": self.parse_continue,
                     "switch": self.parse_switch}
            if lex in table:
                return table[lex]()
            if lex in ("case", "default"):
                raise ParseError(f"'{lex}' label is only allowed inside a switch", t)
            if lex in UNSUPPORTED:
                raise ParseError(f"'{lex}' is not supported in this teaching subset yet", t)
        if self.is_op("{"):
            with self.rule(RULES["Statement"], "Statement → Block"):
                return self.parse_block()
        if self.is_op(";"):
            start = self.cur_idx()
            with self.rule(RULES["Statement"], "Statement → EmptyStmt"):
                self.advance(message="A lone ';' is an empty statement.")
                return self.make("Empty", "EmptyStmt", [], {}, start, "Empty statement.")
        if self.is_struct_def() or self.is_enum_def() or self.is_kw("typedef"):
            with self.rule(RULES["Statement"], "Statement → Declaration (a type definition)"):
                return self.parse_decl_or_function(top=False)
        if self.is_type_start():
            with self.rule(RULES["Statement"], "Statement → Declaration (it starts with a type)"):
                return self.parse_decl_or_function(top=False)
        return self.parse_expr_statement()

    def parse_expr_statement(self):
        start = self.cur_idx()
        with self.rule(RULES["ExprStmt"], "Statement → ExprStmt (an expression followed by ';')"):
            e = self.parse_expr_root("Parse the expression.")
            self.expect_op(";")
            return self.make("ExprStmt", "ExprStmt", [e], {}, start, "An expression used as a statement.")

    def parse_if(self):
        start = self.cur_idx()
        with self.rule(RULES["If"], "Statement → IfStmt"):
            self.advance(message="Keyword 'if'.")
            self.expect_op("(")
            cond = self.parse_expr_root("Parse the condition.")
            self.expect_op(")")
            then = self.parse_statement()
            kids = [cond, then]
            if self.is_kw("else"):
                self.advance(message="Keyword 'else' → the alternative branch follows.")
                kids.append(self.parse_statement())
            return self.make("If", "If", kids, {"has_else": len(kids) == 3}, start,
                             "If statement" + (" with an else branch." if len(kids) == 3 else "."))

    def parse_while(self):
        start = self.cur_idx()
        with self.rule(RULES["While"], "Statement → WhileStmt"):
            self.advance(message="Keyword 'while'.")
            self.expect_op("(")
            cond = self.parse_expr_root("Parse the loop condition.")
            self.expect_op(")")
            body = self.parse_statement()
            return self.make("While", "While", [cond, body], {}, start, "While loop: condition, then body.")

    def parse_do(self):
        start = self.cur_idx()
        with self.rule(RULES["DoWhile"], "Statement → DoWhileStmt"):
            self.advance(message="Keyword 'do'.")
            body = self.parse_statement()
            self.expect_kw("while")
            self.expect_op("(")
            cond = self.parse_expr_root("Parse the loop condition.")
            self.expect_op(")")
            self.expect_op(";")
            return self.make("DoWhile", "DoWhile", [body, cond], {}, start, "Do-while loop: body first, then condition.")

    def empty(self, why):
        idx = self.cur_idx()
        return self.make("Empty", "Empty", [], {}, idx, why, end=idx - 1)

    def parse_for(self):
        start = self.cur_idx()
        with self.rule(RULES["For"], "Statement → ForStmt"):
            self.advance(message="Keyword 'for'.")
            self.expect_op("(")
            if self.is_type_start():
                with self.rule(RULES["Declaration"], "The for-init is a declaration."):
                    init = self.parse_decl_or_function(top=False)
            elif self.is_op(";"):
                init = self.empty("The init part is empty.")
                self.advance(message="';' ends the (empty) init part.")
            else:
                init = self.parse_expr_root("Parse the init expression.")
                self.expect_op(";")
            if self.is_op(";"):
                cond = self.empty("The condition is empty (loops forever).")
            else:
                cond = self.parse_expr_root("Parse the loop condition.")
            self.expect_op(";")
            if self.is_op(")"):
                upd = self.empty("The update part is empty.")
            else:
                upd = self.parse_expr_root("Parse the update expression.")
            self.expect_op(")")
            body = self.parse_statement()
            return self.make("For", "For", [init, cond, upd, body], {}, start,
                             "For loop: init, condition, update, body.")

    def parse_return(self):
        start = self.cur_idx()
        with self.rule(RULES["Return"], "Statement → ReturnStmt"):
            self.advance(message="Keyword 'return'.")
            kids = []
            if not self.is_op(";"):
                kids.append(self.parse_expr_root("Parse the returned value."))
            self.expect_op(";")
            return self.make("Return", "Return", kids, {"has_value": bool(kids)}, start,
                             "Return statement" + (" with a value." if kids else " without a value."))

    def parse_break(self):
        start = self.cur_idx()
        with self.rule(RULES["Break"], "Statement → BreakStmt"):
            self.advance(message="Keyword 'break'.")
            self.expect_op(";")
            return self.make("Break", "Break", [], {}, start, "Break statement.")

    def parse_continue(self):
        start = self.cur_idx()
        with self.rule(RULES["Continue"], "Statement → ContinueStmt"):
            self.advance(message="Keyword 'continue'.")
            self.expect_op(";")
            return self.make("Continue", "Continue", [], {}, start, "Continue statement.")

    def parse_switch(self):
        start = self.cur_idx()
        with self.rule(RULES["Switch"], "Statement → SwitchStmt"):
            self.advance(message="Keyword 'switch'.")
            self.expect_op("(")
            subject = self.parse_expr_root("Parse the value being switched on.")
            self.expect_op(")")
            self.expect_op("{")
            cases = []
            while not self.is_op("}") and not self.at_eof():
                self.take_directives(cases)
                if self.is_op("}") or self.at_eof():
                    break
                sp = self.p
                try:
                    if self.is_kw("case") or self.is_kw("default"):
                        cases.append(self.parse_case())
                    else:
                        raise ParseError("statements inside a switch must follow a 'case' or 'default' label", self.cur())
                except ParseError as e:
                    cases.append(self.recover(e, sp, "statement"))
            if self.at_eof():
                self.soft_error("expected '}' but found end of file (a switch was never closed)", self.cur())
            else:
                self.advance(message="'}' closes the switch.")
            return self.make("Switch", "Switch", [subject] + cases, {"cases": len(cases)}, start,
                             f"Switch with {len(cases)} label(s).")

    def parse_case(self):
        start = self.cur_idx()
        is_case = self.is_kw("case")
        with self.rule(RULES["Case" if is_case else "Default"], "A switch label and the statements under it."):
            kids = []
            if is_case:
                self.advance(message="Keyword 'case'.")
                kids.append(self.parse_conditional())
            else:
                self.advance(message="Keyword 'default'.")
            self.expect_op(":")
            while not (self.is_kw("case") or self.is_kw("default") or self.is_op("}") or self.at_eof()):
                self.take_directives(kids)
                if self.is_kw("case") or self.is_kw("default") or self.is_op("}") or self.at_eof():
                    break
                sp = self.p
                try:
                    kids.append(self.parse_statement())
                except ParseError as e:
                    kids.append(self.recover(e, sp, "statement"))
            return self.make("Case" if is_case else "Default", "Case" if is_case else "Default", kids, {}, start,
                             "Case label with its statements." if is_case else "Default label with its statements.")

    # ---- expressions -------------------------------------------------------------------
    def parse_expr_root(self, message):
        with self.rule(EXPR_ROOT, message):
            return self.parse_comma()

    def parse_comma(self):
        first = self.parse_assignment()
        if not self.is_op(","):
            return first
        items = [first]
        while self.is_op(","):
            self.advance(rule=RULES["Comma"], message="',' (comma operator): evaluate the left side, then the right.")
            items.append(self.parse_assignment())
        return self.make("Comma", "Comma", items, {}, items[0].tok_start, "Comma expression.")

    def parse_assignment(self):
        left = self.parse_conditional()
        t = self.cur()
        if t["type"] == "OPERATOR" and self.canon(t) in ASSIGN_OPS:
            op = self.canon(t)
            self.advance(rule=RULES["Assign"], message=f"Assignment operator '{op}': the right side is parsed next "
                                                      "(assignment is right-associative).")
            right = self.parse_assignment()
            return self.make("Assign", f"Assign {op}", [left, right], {"op": op}, left.tok_start,
                             f"Store the right value into the left side using '{op}'.")
        return left

    def parse_conditional(self):
        cond = self.parse_binary(1)
        if self.is_op("?"):
            self.advance(rule=RULES["Ternary"], message="'?' → this is a conditional (ternary) expression.")
            a = self.parse_assignment()
            self.expect_op(":", rule=RULES["Ternary"])
            b = self.parse_conditional()
            return self.make("Ternary", "Ternary ?:", [cond, a, b], {}, cond.tok_start,
                             "Conditional expression: condition ? value-if-true : value-if-false.")
        return cond

    def parse_binary(self, min_prec):
        left = self.parse_unary()
        while True:
            t = self.cur()
            op = self.canon(t) if t["type"] == "OPERATOR" else None
            if op is None or op not in BIN_PREC or BIN_PREC[op] < min_prec:
                break
            prec = BIN_PREC[op]
            self.advance(rule=level_rule(op),
                         message=f"Operator '{op}' (precedence {prec}, {BIN_LEVEL[op].lower()}): the right operand "
                                 "is parsed next; higher-precedence operators bind first.")
            right = self.parse_binary(prec + 1)
            left = self.make("Binary", f"Binary {op}", [left, right], {"op": op, "level": BIN_LEVEL[op]},
                             left.tok_start, f"Group the two operands around '{op}' ({BIN_LEVEL[op]} level).",
                             rule=level_rule(op))
        return left

    def parse_unary(self):
        t = self.cur()
        start = self.cur_idx()
        if t["type"] == "OPERATOR" and self.canon(t) in PREFIX_OPS:
            op = self.canon(t)
            self.advance(rule=RULES["Unary"], message=f"Prefix operator '{op}': its operand is parsed next.")
            operand = self.parse_unary()
            return self.make("Unary", f"Unary {op}", [operand], {"op": op, "prefix": True}, start,
                             f"Apply prefix '{op}' to the operand.")
        if self.is_kw("sizeof"):
            self.advance(rule=RULES["SizeOf"], message="Keyword 'sizeof'.")
            if self.is_op("(") and self.is_type_start(1):
                self.advance(message="'(' then a type.")
                type_node, base, _ = self.parse_type()
                ptr, ref = self.parse_ptr_ref()
                self.expect_op(")")
                return self.make("SizeOf", "SizeOf", [type_node], {"of": "type", "type": fmt_type(base, ptr, ref)},
                                 start, "Size of a type.")
            operand = self.parse_unary()
            return self.make("SizeOf", "SizeOf", [operand], {"of": "expr"}, start, "Size of an expression.")
        if self.is_op("(") and self.is_type_start(1):
            self.advance(rule=RULES["Cast"], message="'(' followed by a type → this is a cast.")
            type_node, base, _ = self.parse_type()
            ptr, ref = self.parse_ptr_ref()
            self.expect_op(")")
            operand = self.parse_unary()
            return self.make("Cast", f"Cast ({fmt_type(base, ptr, ref)})", [type_node, operand],
                             {"type": base, "pointers": ptr, "type_display": fmt_type(base, ptr, ref)}, start,
                             f"Convert the operand to '{fmt_type(base, ptr, ref)}'.")
        return self.parse_postfix()

    def parse_postfix(self):
        e = self.parse_primary()
        while True:
            t = self.cur()
            if self.is_op("("):
                self.advance(rule=RULES["Call"], message="'(' right after an expression → a function call.")
                args = []
                if not self.is_op(")"):
                    while True:
                        args.append(self.parse_assignment())
                        if self.is_op(","):
                            self.advance(rule=RULES["Call"], message="',' separates the arguments.")
                        else:
                            break
                self.expect_op(")", rule=RULES["Call"])
                name = e.attrs.get("name", "")
                e = self.make("Call", f"Call {name}".strip(), [e] + args, {"name": name, "argc": len(args)},
                              e.tok_start, f"Call with {len(args)} argument(s).")
            elif self.is_op("["):
                self.advance(rule=RULES["Index"], message="'[' → array element access.")
                idx = self.parse_comma()
                self.expect_op("]", rule=RULES["Index"])
                e = self.make("Index", "Index []", [e, idx], {}, e.tok_start, "Array element: base[index].")
            elif self.is_op(".") or self.is_op("->"):
                op = self.canon(t)
                self.advance(rule=RULES["Member"], message=f"'{op}' → member access.")
                member = self.expect_ident("a member name", rule=RULES["Member"])
                e = self.make("Member", f"Member {op}{member['lexeme']}", [e], {"op": op, "name": member["lexeme"]},
                              e.tok_start, f"Access member '{member['lexeme']}'.")
            elif t["type"] == "OPERATOR" and self.canon(t) in ("++", "--"):
                op = self.canon(t)
                self.advance(rule=RULES["Postfix"], message=f"Postfix '{op}' after the operand.")
                e = self.make("Unary", f"Postfix {op}", [e], {"op": op, "prefix": False}, e.tok_start,
                              f"Apply postfix '{op}'.")
            else:
                break
        return e

    def parse_primary(self):
        t = self.cur()
        start = self.cur_idx()
        ty = t["type"]
        if ty == "IDENTIFIER":
            self.advance(rule=RULES["Identifier"], message=f"The identifier '{t['lexeme']}'.")
            if self.cpp and self.is_op("::") and self.peek()["type"] == "IDENTIFIER":
                name = t["lexeme"]
                while self.is_op("::") and self.peek()["type"] == "IDENTIFIER":
                    self.advance(rule=RULES["QualifiedName"], message="'::' → the name is qualified by a scope.")
                    name += "::" + self.advance(rule=RULES["QualifiedName"], message="The scoped name.")["lexeme"]
                return self.make("QualifiedName", f"Name {name}", [], {"name": name}, start,
                                 f"Qualified name '{name}'.")
            return self.make("Identifier", f"Identifier {t['lexeme']}", [], {"name": t["lexeme"]}, start,
                             f"Use of the name '{t['lexeme']}'.")
        if ty in ("INTEGER_LITERAL", "FLOAT_LITERAL", "STRING_LITERAL", "CHAR_LITERAL", "LITERAL"):
            lit_type = {"INTEGER_LITERAL": "int", "FLOAT_LITERAL": "float", "STRING_LITERAL": "string",
                        "CHAR_LITERAL": "char"}.get(ty, "bool" if t["lexeme"] in ("true", "false") else "nullptr")
            self.advance(rule=RULES["Literal"], message=f"The {lit_type} literal {tokdesc(t)}.")
            return self.make("Literal", f"Literal {clip(t['lexeme'], 20)}", [],
                             {"literal_type": lit_type, "value": t.get("value") or t["lexeme"], "text": t["lexeme"]},
                             start, f"A constant value of type {lit_type}.")
        if self.cpp and self.is_kw("this"):
            self.advance(rule=RULES["Identifier"], message="'this' is a pointer to the current object.")
            return self.make("Identifier", "Identifier this", [], {"name": "this", "is_this": True}, start,
                             "The current object.")
        if self.is_op("("):
            self.advance(rule=RULES["Paren"], message="'(' starts a parenthesised expression.")
            inner = self.parse_comma()
            self.expect_op(")", rule=RULES["Paren"])
            inner.attrs["parenthesized"] = True
            return inner
        if t["type"] == "KEYWORD" and t["lexeme"] in UNSUPPORTED:
            raise ParseError(f"'{t['lexeme']}' is not supported in this teaching subset yet", t)
        raise ParseError(f"expected an expression but found {tokdesc(t)}", t)

    # ---- driver ----------------------------------------------------------------------
    def parse(self) -> dict:
        t0 = time.perf_counter()
        with self.rule(RULES["Program"], "Start symbol: a program is a list of top-level items, then end of file."):
            items: list = []
            while True:
                self.take_directives(items)
                if self.at_eof():
                    break
                sp = self.p
                try:
                    items.append(self.parse_external())
                except ParseError as e:
                    items.append(self.recover(e, sp, "top"))
            self.eof_consumed = True
            self.last_idx = self.toks[-1]["index"]
            self.event("match", self.cur_rule(), "End of input reached (EOF token) → no more items.")
            root = self.make("Program", "Program", items, {"items": len(items)}, 0,
                             f"The whole program: {len(items)} top-level item(s).", end=self.last_idx)
        return self._result(root, (time.perf_counter() - t0) * 1000)

    def _result(self, root: Node, elapsed_ms: float) -> dict:
        reachable, stack, depth_of, max_depth = set(), [(root, 1)], {}, 0
        while stack:
            n, d = stack.pop()
            reachable.add(n.id)
            max_depth = max(max_depth, d)
            depth_of[n.id] = d
            stack.extend((c, d + 1) for c in n.children)

        recover_steps = [e["index"] for e in self.events if e["kind"] == "recover"]
        for n in self.nodes:
            if n.id not in reachable:
                n.hidden_at = next((s for s in recover_steps if s >= n.step), len(self.events) - 1)

        outline, order = [], [(root, 0)]
        while order:
            n, d = order.pop()
            outline.append({"depth": d, "text": n.label, "kind": n.kind})
            order.extend((c, d + 1) for c in reversed(n.children))

        kinds = {}
        for n in self.nodes:
            if n.id in reachable:
                kinds[n.kind] = kinds.get(n.kind, 0) + 1
        statement_kinds = {"If", "While", "DoWhile", "For", "Switch", "Return", "Break", "Continue", "ExprStmt", "Empty",
                           "Declaration", "Block", "StructDef", "StructDecl", "Typedef", "EnumDef"}
        expr_kinds = {"Binary", "Unary", "Assign", "Ternary", "Call", "Index", "Member", "Cast", "SizeOf", "Comma",
                      "Identifier", "QualifiedName", "Literal"}
        stats = {
            "nodes": len(reachable), "max_depth": max_depth, "events": len(self.events),
            "functions": kinds.get("FunctionDef", 0), "statements": sum(v for k, v in kinds.items() if k in statement_kinds),
            "expressions": sum(v for k, v in kinds.items() if k in expr_kinds),
            "errors": len(self.issues), "lexical_errors_skipped": self.skipped_lex_errors,
            "rules_used": len({e["rule"] for e in self.events if e["rule"]}),
            "elapsed_ms": round(elapsed_ms, 3),
        }
        return {
            "root": root.id,
            "nodes": [n.to_dict() for n in self.nodes],
            "events": self.events,
            "issues": self.issues,
            "outline": outline,
            "stats": stats,
        }


def parse(lang, lex_tokens) -> dict:
    return CFamilyParser(lang, lex_tokens).parse()