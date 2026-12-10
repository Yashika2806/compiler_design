"""
Phase 2 - Syntax analysis for Solidity (smart contracts).

Re-uses the C-family parser's machinery (token helpers, event recording, node
building, panic-mode recovery, expression precedence climbing) and adds the
Solidity grammar on top. The output has exactly the same shape as for C/C++:
a tree of Node objects plus a list of events the frontend replays.

Supported subset: pragma, import, contract / interface / library (with `is`),
state variables, mapping types, functions, constructor, receive, fallback,
modifiers (definition and use), events, errors, structs, enums, local
variables, tuple declarations such as `(bool ok, ) = ...`, if / for / while /
do, return, emit, revert, unchecked blocks, call options `x.call{value: v}(...)`
and the usual expression operators (including **).
Not supported yet: inline assembly, try/catch, function types, named call
arguments, inline arrays.
"""

import time

from .cparser import CFamilyParser, ParseError, RULES as C_RULES, clip, tokdesc

# ------------------------------------------------------------ operator tables
SOL_LEVELS = [
    ("LogicalOr", ["||"]), ("LogicalAnd", ["&&"]), ("Equality", ["==", "!="]),
    ("Relational", ["<", ">", "<=", ">="]), ("BitwiseOr", ["|"]), ("BitwiseXor", ["^"]),
    ("BitwiseAnd", ["&"]), ("Shift", ["<<", ">>"]), ("Additive", ["+", "-"]),
    ("Multiplicative", ["*", "/", "%"]), ("Exponent", ["**"]),
]
SOL_PREC: dict = {}
SOL_LEVEL: dict = {}
for _i, (_name, _ops) in enumerate(SOL_LEVELS, start=1):
    for _op in _ops:
        SOL_PREC[_op] = _i
        SOL_LEVEL[_op] = _name


def sol_level_rule(op: str) -> str:
    name, i = SOL_LEVEL[op], SOL_PREC[op]
    lower = SOL_LEVELS[i][0] if i < len(SOL_LEVELS) else "Unary"
    ops = " | ".join(f"'{o}'" for o in SOL_LEVELS[i - 1][1])
    return f"{name} → {name} ( {ops} ) {lower}"


VISIBILITY = {"public", "private", "internal", "external"}
MUTABILITY = {"pure", "view", "payable"}
LOCATIONS = {"memory", "storage", "calldata"}
PARAM_WORDS = LOCATIONS | {"indexed"}
STATE_MODS = {"public", "private", "internal", "constant", "immutable", "override"}
SOL_PREFIX = {"+", "-", "!", "~", "++", "--"}
SOL_UNSUPPORTED = {"assembly", "try", "catch"}
SOL_STARTERS = {"if", "while", "do", "for", "return", "break", "continue", "emit", "revert", "unchecked",
                "function", "modifier", "constructor", "event", "error", "struct", "enum", "contract",
                "interface", "library", "pragma", "import", "receive", "fallback"}
EXTRA_STMT = {"Emit", "Revert", "TupleDecl", "TupleAssign", "Placeholder", "StateVar"}
EXTRA_EXPR = {"CallOptions", "New"}

FUNC_RULE = ("FunctionDef → ( 'function' Identifier | 'constructor' | 'receive' | 'fallback' ) Params "
             "( visibility | mutability | 'virtual' | 'override' | ModifierUse )* ( 'returns' Params )? ( Block | ';' )")
LIST_RULE = "ParamList → '(' ( Param ( ',' Param )* )? ')'"

SOL_RULES = {
    "Program": "SourceUnit → ( Pragma | Import | ContractDef )* EOF",
    "Pragma": "Pragma → 'pragma' ( any tokens )* ';'",
    "Import": "Import → 'import' ( any tokens )* ';'",
    "UsingFor": "UsingFor → 'using' ( any tokens )* ';'",
    "Contract": "ContractDef → 'abstract'? ( 'contract' | 'interface' | 'library' ) Identifier "
                "( 'is' Identifier ( ',' Identifier )* )? '{' ContractMember* '}'",
    "StateVar": "StateVar → TypeName ( visibility | 'constant' | 'immutable' | 'override' )* Identifier ( '=' Expr )? ';'",
    "FunctionDef": FUNC_RULE,
    "FunctionDecl": FUNC_RULE,
    "Params": LIST_RULE,
    "Returns": LIST_RULE,
    "Param": "Param → TypeName ( 'memory' | 'storage' | 'calldata' | 'indexed' )? Identifier?",
    "ModifierUse": "ModifierUse → Identifier ( '(' Args? ')' )?",
    "Modifier": "ModifierDef → 'modifier' Identifier Params? ( 'virtual' | 'override' )* ( Block | ';' )",
    "Event": "EventDef → 'event' Identifier Params 'anonymous'? ';'",
    "ErrorDef": "ErrorDef → 'error' Identifier Params ';'",
    "StructDef": "StructDef → 'struct' Identifier '{' ( TypeName Identifier ';' )* '}'",
    "Field": "Field → TypeName Identifier ';'",
    "EnumDef": "EnumDef → 'enum' Identifier '{' Identifier ( ',' Identifier )* '}'",
    "Type": "TypeName → ElementaryType | 'mapping' '(' TypeName '=>' TypeName ')' | Identifier ( '.' Identifier )*  ( '[' Expr? ']' )*",
    "Declaration": "Declaration → TypeName Location? Identifier ( '=' Expr )? ';'",
    "VarDecl": "VarDecl → Identifier ( '=' Expr )?",
    "TupleDecl": "TupleStmt → '(' TupleItem ( ',' TupleItem )* ')' '=' Expr ';'",
    "TupleAssign": "TupleStmt → '(' TupleItem ( ',' TupleItem )* ')' '=' Expr ';'",
    "Emit": "EmitStmt → 'emit' Call ';'",
    "Revert": "RevertStmt → 'revert' Expr? ';'",
    "Placeholder": "Placeholder → '_' ';'   (where the modified function body runs)",
    "Unchecked": "UncheckedBlock → 'unchecked' Block",
    "CallOptions": "CallOptions → Postfix '{' Option ( ',' Option )* '}'",
    "CallOption": "Option → Identifier ':' Assignment",
    "New": "New → 'new' TypeName",
}


class SolidityParser(CFamilyParser):
    def __init__(self, lang, lex_tokens):
        super().__init__(lang, lex_tokens)
        self.cpp = False
        self.type_specs = {w for w, g in lang.keywords.items() if g == "data type"}
        self.quals = set()

    # ---- small overrides ---------------------------------------------------
    def make(self, kind, label, children, attrs, start, message, rule=None, event_kind="reduce", end=None):
        if rule is None and kind in SOL_RULES:
            rule = SOL_RULES[kind]
        return super().make(kind, label, children, attrs, start, message,
                            rule=rule, event_kind=event_kind, end=end)

    def starts_statement(self, tok):
        return tok["type"] == "KEYWORD" and (tok["lexeme"] in SOL_STARTERS or tok["lexeme"] in self.type_specs)

    @staticmethod
    def is_returns(tok):
        return tok["lexeme"] == "returns" and tok["type"] in ("KEYWORD", "IDENTIFIER")

    def is_data_type(self, tok):
        return tok["type"] == "KEYWORD" and self.lang.keywords.get(tok["lexeme"]) == "data type"

    def after_close(self, k, open_, close):
        """Offset just after the bracket that closes the one at offset k (or -1)."""
        depth = 0
        while True:
            t = self.peek(k)
            if t["type"] == "EOF":
                return -1
            if self.is_op(open_, t):
                depth += 1
            elif self.is_op(close, t):
                depth -= 1
                if depth == 0:
                    return k + 1
            k += 1

    def skip_parens(self):
        depth = 0
        while not self.at_eof():
            if self.is_op("("):
                depth += 1
            elif self.is_op(")"):
                depth -= 1
            self.skip()
            if depth == 0:
                break
        self.event("match", self.cur_rule(), "The list of overridden contracts is skipped (not needed here).")

    # ---- types -------------------------------------------------------------
    def parse_sol_type(self):
        start = self.cur_idx()
        t = self.cur()
        with self.rule(SOL_RULES["Type"], "Read a type name: a built-in type, a mapping, or a user-defined type."):
            kids = []
            if self.is_kw("mapping"):
                self.advance(message="Keyword 'mapping' starts a key → value table type.")
                self.expect_op("(")
                k_node, k = self.parse_sol_type()
                self.expect_op("=>", message="'=>' separates the key type from the value type.")
                v_node, v = self.parse_sol_type()
                self.expect_op(")")
                base = f"mapping({k} => {v})"
                kids = [k_node, v_node]
            elif self.is_data_type(t):
                self.advance(message=f"Built-in type '{t['lexeme']}'.")
                base = t["lexeme"]
                if base == "address" and self.is_kw("payable"):
                    self.advance(message="'payable' → this address can receive Ether.")
                    base = "address payable"
            elif t["type"] == "IDENTIFIER":
                name = self.advance(message="A user-defined type name.")["lexeme"]
                while self.is_op(".") and self.peek()["type"] == "IDENTIFIER":
                    self.advance(message="'.' → a qualified type name.")
                    name += "." + self.advance(message="The type name.")["lexeme"]
                base = name
            else:
                raise ParseError(f"expected a type name but found {tokdesc(t)}", t)
            while self.is_op("["):
                self.advance(message="'[' starts an array dimension.")
                if not self.is_op("]"):
                    kids.append(self.parse_assignment())
                self.expect_op("]", message="']' closes the array dimension.")
                base += "[]"
            node = self.make("Type", f"Type {base}", kids, {"type": base, "quals": []}, start,
                             f"The type is '{base}'.")
        return node, base

    def is_decl_start(self, k=0):
        t = self.peek(k)
        if self.is_data_type(t):
            nxt = self.peek(k + 1)
            return not (self.is_op("(", nxt) or self.is_op(".", nxt))   # uint256(x) / bytes.concat are expressions
        if t["type"] != "IDENTIFIER":
            return False
        j = k + 1
        while self.is_op(".", self.peek(j)) and self.peek(j + 1)["type"] == "IDENTIFIER":
            j += 2
        while self.is_op("[", self.peek(j)):
            j = self.after_close(j, "[", "]")
            if j < 0:
                return False
        n = self.peek(j)
        return n["type"] == "IDENTIFIER" or (n["type"] == "KEYWORD" and n["lexeme"] in LOCATIONS)

    # ---- parameters --------------------------------------------------------
    def parse_sol_params(self, kind="Params"):
        start = self.cur_idx()
        hint = "Parse the parameter list." if kind == "Params" else "Parse the list of returned values."
        with self.rule(SOL_RULES[kind], hint):
            self.expect_op("(", message="'(' opens the list.")
            params = []
            if not self.is_op(")"):
                while True:
                    params.append(self.parse_sol_param())
                    if self.is_op(","):
                        self.advance(message="',' → another item follows.")
                    else:
                        break
            self.expect_op(")", message="')' closes the list.")
            return self.make(kind, f"{kind} ({len(params)})", params,
                             {"count": len(params), "variadic": False, "void": False}, start,
                             f"{kind} list with {len(params)} item(s).")

    def parse_sol_param(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["Param"], "One parameter: a type, an optional data location and (usually) a name."):
            type_node, base = self.parse_sol_type()
            loc, indexed = None, False
            while self.cur()["type"] == "KEYWORD" and self.cur()["lexeme"] in PARAM_WORDS:
                w = self.advance(message="A data location or 'indexed' modifier for this parameter.")["lexeme"]
                if w == "indexed":
                    indexed = True
                else:
                    loc = w
            name = ""
            if self.cur()["type"] == "IDENTIFIER":
                name = self.advance(message="The parameter name.")["lexeme"]
            shown = base + (f" {loc}" if loc else "")
            label = name or "(unnamed)"
            return self.make("Param", f"Param {label}", [type_node],
                             {"name": name, "type": base, "location": loc, "indexed": indexed, "type_display": shown},
                             start, f"Parameter '{label}' of type '{shown}'.")

    # ---- top level ---------------------------------------------------------
    def parse_skip_line(self, kind, what):
        start = self.cur_idx()
        kw = self.cur()["lexeme"]
        with self.rule(SOL_RULES[kind], what):
            self.advance(message=f"Keyword '{kw}'.")
            text, prev_end = "", None
            while not self.is_op(";") and not self.at_eof():
                tok = self.cur()
                if prev_end is not None and tok["start"] != prev_end:
                    text += " "
                text += tok["lexeme"]
                prev_end = tok["end"]
                self.skip()
            self.event("match", self.cur_rule(), f"The rest of the line ('{clip(text, 30)}') is read as plain text up to ';'.")
            self.expect_op(";")
            return self.make(kind, f"{kind} {clip(text, 28)}", [], {"text": text}, start,
                             f"{kind} line recorded: {clip(text, 40)}")

    def parse_source_item(self):
        t = self.cur()
        if t["type"] == "KEYWORD":
            lex = t["lexeme"]
            if lex == "pragma":
                return self.parse_skip_line("Pragma", "A pragma tells the compiler which Solidity version to use.")
            if lex == "import":
                return self.parse_skip_line("Import", "An import pulls in code from another file.")
            if lex in ("contract", "interface", "library", "abstract"):
                return self.parse_contract()
            if lex in ("function", "struct", "enum", "error", "event", "using"):
                return self.parse_contract_member()
        raise ParseError(f"expected 'pragma', 'import' or a contract definition but found {tokdesc(t)}", t)

    def parse_contract(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["Contract"], "A contract: its name, optional parents, then its members between braces."):
            abstract = False
            if self.is_kw("abstract"):
                self.advance(message="Keyword 'abstract': this contract cannot be deployed directly.")
                abstract = True
            t = self.cur()
            if not (t["type"] == "KEYWORD" and t["lexeme"] in ("contract", "interface", "library")):
                raise ParseError(f"expected 'contract', 'interface' or 'library' but found {tokdesc(t)}", t)
            kw = self.advance(message=f"Keyword '{t['lexeme']}'.")["lexeme"]
            name = self.expect_ident("a contract name", message="The name of the contract.")["lexeme"]
            parents = []
            if self.is_kw("is"):
                self.advance(message="Keyword 'is' → this contract inherits from the contracts that follow.")
                while True:
                    parents.append(self.expect_ident("a parent contract name", message="A parent contract.")["lexeme"])
                    if self.is_op("("):
                        self.skip_parens()
                    if self.is_op(","):
                        self.advance(message="',' → another parent follows.")
                    else:
                        break
            self.expect_op("{", message="'{' opens the contract body.")
            members = []
            while not self.is_op("}") and not self.at_eof():
                sp = self.p
                try:
                    members.append(self.parse_contract_member())
                except ParseError as e:
                    members.append(self.recover(e, sp, "statement"))
            if self.at_eof():
                self.soft_error("expected '}' but found end of file (the contract was never closed)", self.cur())
            else:
                self.advance(message="'}' closes the contract body.")
            count = lambda k: sum(1 for m in members if m.kind == k)
            return self.make("Contract", f"{kw.capitalize()} {name}", members,
                             {"name": name, "contract_kind": kw, "abstract": abstract, "parents": parents,
                              "state_vars": count("StateVar"),
                              "functions": count("FunctionDef") + count("FunctionDecl"),
                              "modifiers": count("Modifier")},
                             start, f"The {kw} '{name}' with {len(members)} member(s).")

    # ---- contract members --------------------------------------------------
    def parse_contract_member(self):
        t = self.cur()
        if t["type"] == "KEYWORD":
            lex = t["lexeme"]
            if lex in ("function", "constructor", "receive", "fallback"):
                return self.parse_function()
            if lex == "modifier":
                return self.parse_modifier()
            if lex == "event":
                return self.parse_event()
            if lex == "error":
                return self.parse_error_def()
            if lex == "struct":
                return self.parse_struct()
            if lex == "enum":
                return self.parse_enum()
            if lex == "using":
                return self.parse_skip_line("UsingFor", "A 'using ... for ...' line attaches library functions to a type.")
        return self.parse_state_var()

    def parse_state_var(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["StateVar"], "A state variable: it is stored permanently on the blockchain."):
            type_node, base = self.parse_sol_type()
            vis, flags = "internal", []
            while self.cur()["type"] == "KEYWORD" and self.cur()["lexeme"] in STATE_MODS:
                w = self.advance(message="A visibility or mutability word for this variable.")["lexeme"]
                if w in VISIBILITY:
                    vis = w
                else:
                    flags.append(w)
            name = self.expect_ident("a variable name", message="The name of the state variable.")["lexeme"]
            kids, has_init = [type_node], False
            if self.is_op("="):
                self.advance(message="'=' → an initial value follows.")
                has_init = True
                kids.append(self.parse_assignment())
            self.expect_op(";")
            return self.make("StateVar", f"StateVar {name}", kids,
                             {"name": name, "type": base, "visibility": vis, "constant": "constant" in flags,
                              "immutable": "immutable" in flags, "has_init": has_init}, start,
                             f"State variable '{name}' of type '{base}' ({vis}).")

    def parse_function(self):
        start = self.cur_idx()
        kw = self.cur()["lexeme"]
        with self.rule(SOL_RULES["FunctionDef"], f"A {kw} definition: header (name, parameters, attributes), then the body."):
            self.advance(message=f"Keyword '{kw}'.")
            if kw == "function":
                t = self.cur()
                if t["type"] == "IDENTIFIER" or (t["type"] == "KEYWORD" and t["lexeme"] in ("fallback", "receive")):
                    name = self.advance(message="The name of the function.")["lexeme"]
                else:
                    raise ParseError(f"expected a function name but found {tokdesc(t)}", t)
            else:
                name = kw
            params = self.parse_sol_params("Params")
            kids = [params]
            vis, mut, mods, flags, returns = "default", "nonpayable", [], [], None
            while True:
                c = self.cur()
                if self.is_returns(c) and returns is None:
                    self.advance(message="'returns' introduces the values this function gives back.")
                    returns = self.parse_sol_params("Returns")
                    kids.append(returns)
                elif c["type"] == "KEYWORD" and c["lexeme"] in VISIBILITY:
                    vis = self.advance(message=f"Visibility '{c['lexeme']}': who may call this function.")["lexeme"]
                elif c["type"] == "KEYWORD" and c["lexeme"] in MUTABILITY:
                    mut = self.advance(message=f"State mutability '{c['lexeme']}'.")["lexeme"]
                elif c["type"] == "KEYWORD" and c["lexeme"] in ("virtual", "override"):
                    w = self.advance(message=f"Attribute '{c['lexeme']}'.")["lexeme"]
                    flags.append(w)
                    if w == "override" and self.is_op("("):
                        self.skip_parens()
                elif c["type"] == "IDENTIFIER":
                    m = self.parse_modifier_use()
                    mods.append(m.attrs["name"])
                    kids.append(m)
                else:
                    break
            has_body = self.is_op("{")
            if has_body:
                kids.append(self.parse_block())
            elif self.is_op(";"):
                self.advance(message="';' → only a declaration, there is no body.")
            else:
                raise ParseError(f"expected '{{' or ';' after the function header but found {tokdesc(self.cur())}", self.cur())
            ret = ", ".join(p.attrs.get("type", "") for p in returns.children) if returns else "none"
            kind = "FunctionDef" if has_body else "FunctionDecl"
            label = "Constructor" if kw == "constructor" else f"{kind} {name}"
            return self.make(kind, label, kids,
                             {"name": name, "fn_kind": kw, "visibility": vis, "mutability": mut, "modifiers": mods,
                              "virtual": "virtual" in flags, "return_type": ret,
                              "param_count": params.attrs["count"], "has_body": has_body}, start,
                             f"{kw.capitalize()} '{name}' ({vis}, {mut}) with {params.attrs['count']} parameter(s).")

    def parse_modifier_use(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["ModifierUse"], "A modifier is applied: its code wraps this function."):
            name = self.advance(message="The modifier (or base constructor) being applied.")["lexeme"]
            args = []
            if self.is_op("("):
                self.advance(message="'(' → arguments for the modifier.")
                if not self.is_op(")"):
                    while True:
                        args.append(self.parse_assignment())
                        if self.is_op(","):
                            self.advance(message="',' separates the arguments.")
                        else:
                            break
                self.expect_op(")")
            return self.make("ModifierUse", f"ModifierUse {name}", args, {"name": name}, start,
                             f"Modifier '{name}' runs around the function body.")

    def parse_modifier(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["Modifier"], "A modifier: reusable checks that wrap a function."):
            self.advance(message="Keyword 'modifier'.")
            name = self.expect_ident("a modifier name", message="The name of the modifier.")["lexeme"]
            kids = []
            if self.is_op("("):
                kids.append(self.parse_sol_params("Params"))
            while self.cur()["type"] == "KEYWORD" and self.cur()["lexeme"] in ("virtual", "override"):
                w = self.advance(message="Modifier attribute.")["lexeme"]
                if w == "override" and self.is_op("("):
                    self.skip_parens()
            if self.is_op("{"):
                kids.append(self.parse_block())
            else:
                self.expect_op(";", message="';' → declaration only.")
            return self.make("Modifier", f"Modifier {name}", kids, {"name": name}, start,
                             f"Modifier '{name}'. The '_;' inside it marks where the function body runs.")

    def parse_event(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["Event"], "An event: a log entry the contract can emit."):
            self.advance(message="Keyword 'event'.")
            name = self.expect_ident("an event name", message="The name of the event.")["lexeme"]
            params = self.parse_sol_params("Params")
            if self.is_kw("anonymous"):
                self.advance(message="'anonymous' → the event name is not logged.")
            self.expect_op(";")
            return self.make("Event", f"Event {name}", [params], {"name": name}, start, f"Event '{name}'.")

    def parse_error_def(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["ErrorDef"], "A custom error that 'revert' can use."):
            self.advance(message="Keyword 'error'.")
            name = self.expect_ident("an error name", message="The name of the error.")["lexeme"]
            params = self.parse_sol_params("Params")
            self.expect_op(";")
            return self.make("ErrorDef", f"ErrorDef {name}", [params], {"name": name}, start, f"Custom error '{name}'.")

    def parse_struct(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["StructDef"], "A struct groups several fields into one type."):
            self.advance(message="Keyword 'struct'.")
            name = self.expect_ident("a struct name", message="The name of the struct.")["lexeme"]
            self.expect_op("{", message="'{' opens the field list.")
            fields = []
            while not self.is_op("}") and not self.at_eof():
                fstart = self.cur_idx()
                with self.rule(SOL_RULES["Field"], "One field: a type and a name."):
                    ftype, base = self.parse_sol_type()
                    fname = self.expect_ident("a field name", message="The field name.")["lexeme"]
                    self.expect_op(";")
                    fields.append(self.make("Field", f"Field {fname}", [ftype], {"name": fname, "type": base},
                                            fstart, f"Field '{fname}' of type '{base}'."))
            self.expect_op("}", message="'}' closes the struct.")
            return self.make("StructDef", f"StructDef {name}", fields, {"name": name, "fields": len(fields)},
                             start, f"Struct '{name}' with {len(fields)} field(s).")

    def parse_enum(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["EnumDef"], "An enum is a fixed list of named values."):
            self.advance(message="Keyword 'enum'.")
            name = self.expect_ident("an enum name", message="The name of the enum.")["lexeme"]
            self.expect_op("{", message="'{' opens the value list.")
            values = []
            while True:
                values.append(self.expect_ident("an enum value", message="One value of the enum.")["lexeme"])
                if self.is_op(","):
                    self.advance(message="',' → another value follows.")
                else:
                    break
            self.expect_op("}", message="'}' closes the enum.")
            return self.make("EnumDef", f"EnumDef {name}", [], {"name": name, "values": values}, start,
                             f"Enum '{name}' with {len(values)} value(s).")

    # ---- statements --------------------------------------------------------
    def parse_statement(self):
        t = self.cur()
        if t["type"] == "KEYWORD":
            lex = t["lexeme"]
            table = {"if": self.parse_if, "while": self.parse_while, "do": self.parse_do,
                     "for": self.parse_sol_for, "return": self.parse_return, "break": self.parse_break,
                     "continue": self.parse_continue, "emit": self.parse_emit, "revert": self.parse_revert,
                     "unchecked": self.parse_unchecked}
            if lex in table:
                return table[lex]()
            if lex in SOL_UNSUPPORTED:
                raise ParseError(f"'{lex}' is not supported in this teaching subset yet", t)
        if self.is_op("{"):
            with self.rule(C_RULES["Statement"], "Statement → Block"):
                return self.parse_block()
        if self.is_op(";"):
            start = self.cur_idx()
            with self.rule(C_RULES["Statement"], "Statement → EmptyStmt"):
                self.advance(message="A lone ';' is an empty statement.")
                return self.make("Empty", "EmptyStmt", [], {}, start, "Empty statement.")
        if t["type"] == "IDENTIFIER" and t["lexeme"] == "_" and self.is_op(";", self.peek()):
            start = self.cur_idx()
            with self.rule(SOL_RULES["Placeholder"], "The placeholder inside a modifier."):
                self.advance(message="'_' marks where the body of the modified function runs.")
                self.advance(message="';' ends the placeholder.")
                return self.make("Placeholder", "Placeholder _", [], {}, start,
                                 "The modified function's body is inserted here.")
        if self.is_op("("):
            j = self.after_close(0, "(", ")")
            nxt = self.peek(j) if j >= 0 else None
            if nxt is not None and nxt["type"] == "OPERATOR" and nxt["lexeme"] == "=":
                return self.parse_tuple_stmt()
        if self.is_decl_start():
            with self.rule(C_RULES["Statement"], "Statement → Declaration (it starts with a type)"):
                return self.parse_var_decl_stmt()
        return self.parse_expr_statement()

    def decl_parts(self, with_init):
        type_node, base = self.parse_sol_type()
        loc = None
        if self.cur()["type"] == "KEYWORD" and self.cur()["lexeme"] in LOCATIONS:
            loc = self.advance(message="A data location: where this value lives (memory, storage or calldata).")["lexeme"]
        name_tok = self.expect_ident("a variable name", message="The name being declared.")
        kids, has_init = [], False
        if with_init and self.is_op("="):
            self.advance(message="'=' → an initial value follows.")
            has_init = True
            kids.append(self.parse_assignment())
        name = name_tok["lexeme"]
        shown = base + (f" {loc}" if loc else "")
        vd = self.make("VarDecl", f"VarDecl {name}", kids,
                       {"name": name, "type": base, "location": loc, "has_init": has_init, "type_display": shown},
                       name_tok["index"], f"Variable '{name}' of type '{shown}'" + (" with an initial value." if has_init else "."))
        return type_node, vd, base, name

    def parse_var_decl_stmt(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["Declaration"], "A local variable: type, optional data location, name, optional value."):
            type_node, vd, base, name = self.decl_parts(True)
            self.expect_op(";")
            return self.make("Declaration", "Declaration", [type_node, vd], {"type": base, "names": [name]}, start,
                             f"Declaration of {name} with type '{base}'.")

    def parse_tuple_stmt(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["TupleDecl"], "A tuple on the left of '=': several values are unpacked at once."):
            self.advance(message="'(' starts the tuple.")
            comps, names, has_decl = [], [], False
            while True:
                if self.is_op(",") or self.is_op(")"):
                    comps.append(self.empty("This slot is left blank, so that value is ignored."))
                elif self.is_decl_start():
                    ts = self.cur_idx()
                    type_node, vd, base, name = self.decl_parts(False)
                    comps.append(self.make("Declaration", "Declaration", [type_node, vd],
                                           {"type": base, "names": [name]}, ts, f"Tuple item: new variable '{name}'."))
                    names.append(name)
                    has_decl = True
                else:
                    comps.append(self.parse_assignment())
                if self.is_op(","):
                    self.advance(message="',' → another tuple item follows.")
                    continue
                break
            self.expect_op(")", message="')' closes the tuple.")
            self.expect_op("=", message="'=' → the right side is unpacked into the tuple items.")
            value = self.parse_assignment()
            self.expect_op(";")
            kind = "TupleDecl" if has_decl else "TupleAssign"
            return self.make(kind, kind, comps + [value], {"names": names, "count": len(comps)}, start,
                             "Several values are unpacked from the right side" + (" into new variables." if has_decl else "."))

    def parse_sol_for(self):
        start = self.cur_idx()
        with self.rule(C_RULES["For"], "Statement → ForStmt"):
            self.advance(message="Keyword 'for'.")
            self.expect_op("(")
            if self.is_decl_start():
                init = self.parse_var_decl_stmt()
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
            return self.make("For", "For", [init, cond, upd, body], {}, start, "For loop: init, condition, update, body.")

    def parse_emit(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["Emit"], "Statement → EmitStmt"):
            self.advance(message="Keyword 'emit' → write an event to the blockchain log.")
            e = self.parse_expr_root("Parse the event call.")
            self.expect_op(";")
            return self.make("Emit", "Emit", [e], {"event": e.attrs.get("name", "")}, start,
                             f"Emit the event '{e.attrs.get('name', '')}'.")

    def parse_revert(self):
        start = self.cur_idx()
        with self.rule(SOL_RULES["Revert"], "Statement → RevertStmt"):
            self.advance(message="Keyword 'revert' → undo everything this transaction did.")
            kids = []
            if not self.is_op(";"):
                kids.append(self.parse_expr_root("Parse the error or message."))
            self.expect_op(";")
            return self.make("Revert", "Revert", kids, {}, start, "Stop and undo all changes.")

    def parse_unchecked(self):
        with self.rule(SOL_RULES["Unchecked"], "A block where overflow checks are switched off."):
            self.advance(message="Keyword 'unchecked' → arithmetic in this block is NOT checked for overflow.")
            blk = self.parse_block()
            blk.attrs["unchecked"] = True
            blk.label = "Block (unchecked)"
            return blk

    # ---- expressions -------------------------------------------------------
    def parse_binary(self, min_prec):
        left = self.parse_unary()
        while True:
            t = self.cur()
            op = self.canon(t) if t["type"] == "OPERATOR" else None
            if op is None or op not in SOL_PREC or SOL_PREC[op] < min_prec:
                break
            prec = SOL_PREC[op]
            self.advance(rule=sol_level_rule(op),
                         message=f"Operator '{op}' (precedence {prec}, {SOL_LEVEL[op].lower()}): the right operand "
                                 "is parsed next; higher-precedence operators bind first.")
            right = self.parse_binary(prec if op == "**" else prec + 1)
            left = self.make("Binary", f"Binary {op}", [left, right], {"op": op, "level": SOL_LEVEL[op]},
                             left.tok_start, f"Group the two operands around '{op}' ({SOL_LEVEL[op]} level).",
                             rule=sol_level_rule(op))
        return left

    def parse_unary(self):
        t = self.cur()
        start = self.cur_idx()
        if t["type"] == "OPERATOR" and self.canon(t) in SOL_PREFIX:
            op = self.canon(t)
            self.advance(rule=C_RULES["Unary"], message=f"Prefix operator '{op}': its operand is parsed next.")
            operand = self.parse_unary()
            return self.make("Unary", f"Unary {op}", [operand], {"op": op, "prefix": True}, start,
                             f"Apply prefix '{op}' to the operand.")
        if self.is_kw("delete"):
            self.advance(rule=C_RULES["Unary"], message="Keyword 'delete' resets a variable to its default value.")
            operand = self.parse_unary()
            return self.make("Unary", "Unary delete", [operand], {"op": "delete", "prefix": True}, start,
                             "Reset the operand to its default value.")
        return self.parse_postfix()

    def parse_postfix(self):
        e = self.parse_primary()
        while True:
            t = self.cur()
            if self.is_op("("):
                self.advance(rule=C_RULES["Call"], message="'(' right after an expression → a function call.")
                args = []
                if not self.is_op(")"):
                    while True:
                        args.append(self.parse_assignment())
                        if self.is_op(","):
                            self.advance(rule=C_RULES["Call"], message="',' separates the arguments.")
                        else:
                            break
                self.expect_op(")", rule=C_RULES["Call"])
                name = e.attrs.get("name", "")
                e = self.make("Call", f"Call {name}".strip(), [e] + args, {"name": name, "argc": len(args)},
                              e.tok_start, f"Call with {len(args)} argument(s).")
            elif self.is_op("["):
                self.advance(rule=C_RULES["Index"], message="'[' → element access (array index or mapping key).")
                idx = self.parse_comma()
                self.expect_op("]", rule=C_RULES["Index"])
                e = self.make("Index", "Index []", [e, idx], {}, e.tok_start, "Element access: base[key].")
            elif self.is_op("."):
                self.advance(rule=C_RULES["Member"], message="'.' → member access.")
                m = self.cur()
                if m["type"] not in ("IDENTIFIER", "KEYWORD"):
                    raise ParseError(f"expected a member name but found {tokdesc(m)}", m)
                self.advance(rule=C_RULES["Member"], message=f"The member name '{m['lexeme']}'.")
                e = self.make("Member", f"Member .{m['lexeme']}", [e], {"op": ".", "name": m["lexeme"]},
                              e.tok_start, f"Access member '{m['lexeme']}'.")
            elif self.is_op("{") and self.peek()["type"] == "IDENTIFIER" and self.is_op(":", self.peek(2)):
                self.advance(rule=SOL_RULES["CallOptions"],
                             message="'{' right after a call target → call options (for example the amount of Ether to send).")
                opts, names = [], []
                while True:
                    ostart = self.cur_idx()
                    nm = self.expect_ident("an option name (value, gas, salt)", rule=SOL_RULES["CallOption"],
                                           message="The option name.")["lexeme"]
                    self.expect_op(":", rule=SOL_RULES["CallOption"], message="':' separates the option name from its value.")
                    val = self.parse_assignment()
                    opts.append(self.make("CallOption", f"Option {nm}", [val], {"name": nm}, ostart,
                                          f"Option '{nm}' is set to the value on the right."))
                    names.append(nm)
                    if self.is_op(","):
                        self.advance(rule=SOL_RULES["CallOptions"], message="',' → another option follows.")
                    else:
                        break
                self.expect_op("}", rule=SOL_RULES["CallOptions"], message="'}' closes the call options.")
                e = self.make("CallOptions", "CallOptions {" + ", ".join(names) + "}", [e] + opts,
                              {"name": e.attrs.get("name", ""), "options": names}, e.tok_start,
                              "The call is made with these extra options.")
            elif t["type"] == "OPERATOR" and self.canon(t) in ("++", "--"):
                op = self.canon(t)
                self.advance(rule=C_RULES["Postfix"], message=f"Postfix '{op}' after the operand.")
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
            self.advance(rule=C_RULES["Identifier"], message=f"The identifier '{t['lexeme']}'.")
            return self.make("Identifier", f"Identifier {t['lexeme']}", [], {"name": t["lexeme"]}, start,
                             f"Use of the name '{t['lexeme']}'.")
        if ty in ("INTEGER_LITERAL", "FLOAT_LITERAL", "STRING_LITERAL", "LITERAL"):
            lit_type = {"INTEGER_LITERAL": "int", "FLOAT_LITERAL": "fixed", "STRING_LITERAL": "string"}.get(ty, "bool")
            self.advance(rule=C_RULES["Literal"], message=f"The {lit_type} literal {tokdesc(t)}.")
            attrs = {"literal_type": lit_type, "value": t.get("value") or t["lexeme"], "text": t["lexeme"]}
            label = f"Literal {clip(t['lexeme'], 20)}"
            nxt = self.cur()
            if ty in ("INTEGER_LITERAL", "FLOAT_LITERAL") and nxt["type"] == "KEYWORD" \
                    and self.lang.keywords.get(nxt["lexeme"]) == "unit":
                self.advance(rule=C_RULES["Literal"], message=f"Unit '{nxt['lexeme']}' multiplies the number.")
                attrs["unit"] = nxt["lexeme"]
                label += f" {nxt['lexeme']}"
            return self.make("Literal", label, [], attrs, start, f"A constant value of type {lit_type}.")
        if ty == "KEYWORD":
            lex = t["lexeme"]
            if lex in ("this", "super"):
                self.advance(rule=C_RULES["Identifier"], message=f"'{lex}' refers to the current contract.")
                return self.make("Identifier", f"Identifier {lex}", [], {"name": lex, "is_this": lex == "this"},
                                 start, "The current contract.")
            if lex == "payable" or self.is_data_type(t):
                self.advance(rule=C_RULES["Identifier"], message=f"'{lex}' used like a function: a type conversion.")
                return self.make("Identifier", f"Identifier {lex}", [], {"name": lex, "is_type": True}, start,
                                 f"The type name '{lex}' used for a conversion.")
            if lex == "new":
                with self.rule(SOL_RULES["New"], "'new' creates a new contract."):
                    self.advance(message="Keyword 'new'.")
                    type_node, base = self.parse_sol_type()
                    return self.make("New", f"New {base}", [type_node], {"type": base}, start,
                                     f"Create a new '{base}' contract.")
        if self.is_op("("):
            self.advance(rule=C_RULES["Paren"], message="'(' starts a parenthesised expression.")
            inner = self.parse_comma()
            self.expect_op(")", rule=C_RULES["Paren"])
            inner.attrs["parenthesized"] = True
            return inner
        raise ParseError(f"expected an expression but found {tokdesc(t)}", t)

    # ---- driver ------------------------------------------------------------
    def parse(self) -> dict:
        t0 = time.perf_counter()
        with self.rule(SOL_RULES["Program"], "Start symbol: a Solidity file is a list of pragmas, imports and contracts, then end of file."):
            items: list = []
            while not self.at_eof():
                sp = self.p
                try:
                    items.append(self.parse_source_item())
                except ParseError as e:
                    items.append(self.recover(e, sp, "top"))
            self.eof_consumed = True
            self.last_idx = self.toks[-1]["index"]
            self.event("match", self.cur_rule(), "End of input reached (EOF token) → no more items.")
            root = self.make("Program", "Program", items, {"items": len(items)}, 0,
                             f"The whole file: {len(items)} top-level item(s).", end=self.last_idx)
        return self._result(root, (time.perf_counter() - t0) * 1000)

    def _result(self, root, elapsed_ms):
        res = super()._result(root, elapsed_ms)
        seen, stack, stmts, exprs = set(), [root], 0, 0
        while stack:
            n = stack.pop()
            if n.id in seen:
                continue
            seen.add(n.id)
            if n.kind in EXTRA_STMT:
                stmts += 1
            elif n.kind in EXTRA_EXPR:
                exprs += 1
            stack.extend(n.children)
        res["stats"]["statements"] += stmts
        res["stats"]["expressions"] += exprs
        return res


def parse_solidity(lang, lex_tokens) -> dict:
    return SolidityParser(lang, lex_tokens).parse()