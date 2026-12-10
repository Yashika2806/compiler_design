import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from compiler_lab.languages import get_language
from compiler_lab.lexer import lex
from compiler_lab.cparser import parse


def run(lang_id, src):
    lang = get_language(lang_id)
    return parse(lang, lex(lang, src)["tokens"])


def by_id(r):
    return {n["id"]: n for n in r["nodes"]}


def find(r, kind):
    return [n for n in r["nodes"] if n["kind"] == kind and n["hidden_at"] is None]


def kinds_of(r, nid):
    return [by_id(r)[c]["kind"] for c in by_id(r)[nid]["children"]]


# ------------------------------------------------------------------ C structs
def test_c_struct_definition_and_use():
    r = run("c", "struct Student { int roll; float marks; };\n"
                 "int main() { struct Student s; s.roll = 1; return 0; }")
    assert r["issues"] == []
    sd = find(r, "StructDef")[0]
    assert sd["label"] == "Struct Student"
    assert sd["attrs"]["fields"] == 2 and sd["attrs"]["methods"] == 0
    assert kinds_of(r, sd["id"]) == ["Declaration", "Declaration"]
    local = [n for n in find(r, "VarDecl") if n["attrs"]["name"] == "s"][0]
    assert local["attrs"]["type"] == "struct Student"


def test_c_struct_fields_have_public_access_and_owner():
    r = run("c", "struct P { int x, y; };")
    decl = find(r, "Declaration")[0]
    assert decl["attrs"]["access"] == "public" and decl["attrs"]["member_of"] == "P"
    assert decl["attrs"]["names"] == ["x", "y"]


def test_c_self_referential_struct_and_pointer_members():
    r = run("c", "struct Node { int v; struct Node *next; };\n"
                 "int main() { struct Node n; n.next = 0; struct Node *p = &n; p->v = 3; return 0; }")
    assert r["issues"] == []
    nxt = [n for n in find(r, "VarDecl") if n["attrs"]["name"] == "next"][0]["attrs"]
    assert nxt["type"] == "struct Node" and nxt["pointers"] == 1


def test_c_struct_with_variables_in_same_declaration():
    r = run("c", "struct P { int x; } p1, *p2;")
    assert r["issues"] == []
    decl = find(r, "Declaration")[-1]
    assert kinds_of(r, decl["id"]) == ["StructDef", "VarDecl", "VarDecl"]
    assert decl["attrs"]["names"] == ["p1", "p2"]


def test_c_forward_declaration_and_array_of_structs():
    r = run("c", "struct N;\nstruct N { int a; };\nstruct N arr[4];")
    assert r["issues"] == []
    assert len(find(r, "StructDecl")) == 1
    arr = [n for n in find(r, "VarDecl") if n["attrs"]["name"] == "arr"][0]
    assert arr["attrs"]["dims"] == 1


def test_c_struct_initializer_list():
    r = run("c", "struct P { int x; int y; };\nstruct P p = {1, 2};")
    assert r["issues"] == []
    assert find(r, "InitList")[0]["attrs"]["count"] == 2


def test_struct_local_definition_inside_function():
    r = run("c", "int main() { struct T { int a; }; struct T t; return 0; }")
    assert r["issues"] == []
    assert len(find(r, "StructDef")) == 1


def test_sizeof_and_cast_with_struct_types():
    r = run("c", "struct S { int a; };\nint main() { int n = sizeof(struct S); struct S *p = (struct S *)0; return n; }")
    assert r["issues"] == []
    assert len(find(r, "SizeOf")) == 1 and len(find(r, "Cast")) == 1


def test_struct_name_alone_is_not_a_type_in_c():
    r = run("c", "struct Point { int x; };\nint main() { Point p; return 0; }")
    assert r["issues"], "C requires the 'struct' keyword (or a typedef) before the type name"


def test_c_struct_cannot_contain_functions():
    r = run("c", "struct S { int f() { return 1; } };")
    assert "cannot contain functions" in r["issues"][0]["message"]


def test_error_inside_struct_body_recovers():
    r = run("c", "struct S { int a int b; };\nint x;")
    assert len(r["issues"]) == 1
    assert find(r, "StructDef") and any(n["attrs"].get("names") == ["x"] for n in find(r, "Declaration"))
    assert any(n["attrs"].get("names") == ["b"] for n in find(r, "Declaration"))


def test_unclosed_struct_reports_once():
    r = run("c", "struct S { int a;")
    assert len(r["issues"]) == 1 and "never closed" in r["issues"][0]["message"]
    assert find(r, "StructDef")


# ------------------------------------------------------------------- typedef
def test_typedef_simple_and_use():
    r = run("c", "typedef unsigned int uint;\nint main() { uint a = 1; return 0; }")
    assert r["issues"] == []
    td = find(r, "Typedef")[0]
    assert td["attrs"] == {"name": "uint", "type": "unsigned int", "pointers": 0}
    assert [n for n in find(r, "VarDecl") if n["attrs"]["name"] == "a"][0]["attrs"]["type"] == "uint"


def test_typedef_struct_anonymous_and_tagged():
    r = run("c", "typedef struct { int a; } T;\ntypedef struct Node { int v; struct Node *next; } Node;\n"
                 "int main() { T t; Node n; return 0; }")
    assert r["issues"] == []
    assert [t["attrs"]["name"] for t in find(r, "Typedef")] == ["T", "Node"]
    assert find(r, "StructDef")[0]["attrs"]["typedef_name"] == "T"


def test_typedef_pointer_alias():
    r = run("c", "typedef char *string_t;\nstring_t s;")
    assert r["issues"] == []
    assert find(r, "Typedef")[0]["attrs"]["pointers"] == 1


def test_type_name_is_unknown_before_typedef():
    assert run("c", "uint a;")["issues"]


# ------------------------------------------------------------------ C++ classes
CLASS_SRC = """class Account {
private:
    int balance;
public:
    Account(int start) : balance(start) {}
    ~Account() {}
    void deposit(int a) { balance += a; }
    int get() const { return this->balance; }
};
int main() { Account acc(100); acc.deposit(5); return acc.get(); }
"""


def test_cpp_class_full():
    r = run("cpp", CLASS_SRC)
    assert r["issues"] == []
    cls = find(r, "StructDef")[0]
    assert cls["label"] == "Class Account"
    assert kinds_of(r, cls["id"]) == ["AccessSpec", "Declaration", "AccessSpec", "Constructor", "Destructor",
                                     "FunctionDef", "FunctionDef"]
    assert cls["attrs"]["fields"] == 1 and cls["attrs"]["methods"] == 2


def test_cpp_access_levels_are_recorded():
    r = run("cpp", CLASS_SRC)
    nodes = {n["label"]: n for n in r["nodes"] if n["hidden_at"] is None}
    deposit = nodes["FunctionDef deposit"]["attrs"]
    assert deposit["access"] == "public" and deposit["member_of"] == "Account"
    balance = [n for n in find(r, "Declaration") if n["attrs"].get("names") == ["balance"]][0]
    assert balance["attrs"]["access"] == "private"


def test_cpp_struct_default_public_class_default_private():
    r = run("cpp", "struct S { int a; };\nclass C { int b; };")
    decls = [n for n in find(r, "Declaration")]
    assert {d["attrs"]["names"][0]: d["attrs"]["access"] for d in decls} == {"a": "public", "b": "private"}


def test_cpp_constructor_with_initializer_list():
    r = run("cpp", "class P { int x; int y; public: P(int a, int b) : x(a), y(b) {} };")
    assert r["issues"] == []
    ctor = find(r, "Constructor")[0]
    assert kinds_of(r, ctor["id"]) == ["Params", "MemberInit", "MemberInit", "Block"]
    assert ctor["attrs"]["param_count"] == 2


def test_cpp_const_method_flag():
    r = run("cpp", "class C { public: int f() const { return 1; } int g() { return 2; } };")
    flags = {n["attrs"]["name"]: n["attrs"]["const_method"] for n in find(r, "FunctionDef")}
    assert flags == {"f": True, "g": False}


def test_cpp_direct_initialization_and_default_construction():
    r = run("cpp", "class A { public: A() {} A(int x) {} };\nint main() { A a; A b(5); A c(1); return 0; }")
    assert r["issues"] == []
    vd = {n["attrs"]["name"]: n["attrs"] for n in find(r, "VarDecl") if n["attrs"]["name"] in ("a", "b", "c")}
    assert vd["a"]["direct_init"] is False and vd["b"]["direct_init"] is True and vd["b"]["ctor_args"] == 1


def test_cpp_methods_defined_outside_class():
    r = run("cpp", """class A { int v; public: A(int x); int get() const; ~A(); };
A::A(int x) : v(x) {}
int A::get() const { return v; }
A::~A() {}""")
    assert r["issues"] == []
    ctors = find(r, "Constructor")
    assert [c["attrs"]["has_body"] for c in ctors] == [False, True]
    outside = [n for n in find(r, "FunctionDef") if "::" in n["attrs"]["name"]][0]
    assert outside["attrs"]["name"] == "A::get" and outside["attrs"]["member_of"] == "A"
    assert len(find(r, "Destructor")) == 2


def test_cpp_class_name_usable_without_keyword_and_with_struct_keyword():
    r = run("cpp", "struct P { int x; };\nP a;\nstruct P b;\nclass Q { int y; };\nQ c;")
    assert r["issues"] == []
    assert {n["attrs"]["type"] for n in find(r, "VarDecl") if n["attrs"]["name"] in ("a", "b")} == {"P"}


def test_cpp_this_and_member_chains():
    r = run("cpp", "class N { public: N *next; int v; void set() { this->v = 1; next->v = 2; } };")
    assert r["issues"] == []
    assert any(n["attrs"].get("is_this") for n in find(r, "Identifier"))


def test_cpp_pointer_to_self_inside_class():
    r = run("cpp", "class Node { public: int v; Node *next; Node(int x) : v(x), next(0) {} };")
    assert r["issues"] == []


def test_cpp_inheritance_is_reported_not_supported():
    r = run("cpp", "class A {}; class B : public A {};")
    assert any("inheritance" in i["message"] for i in r["issues"])


def test_class_is_an_identifier_in_c():
    r = run("c", "int main() { int class = 1; return class; }")
    assert r["issues"] == []
    # 'class' is lexed as a plain identifier in C, so it can be used as a variable name
    assert [t["type"] for t in lex(get_language("c"), "class")["tokens"]][0] == "IDENTIFIER"


def test_access_label_outside_class_is_an_error():
    assert run("cpp", "public: int x;")["issues"]


def test_garbage_inside_class_terminates():
    for src in ["class { ", "class A { public: ~ };", "class A { A( };", "struct { int", "typedef", "typedef struct",
                "class A { int f( };", "A::", "struct S { : };"]:
        r = run("cpp", src)
        assert r["nodes"], src


# ------------------------------------------------------- trace invariants
STRUCT_SOURCES = [
    ("c", "struct Student { int roll; float marks; };\nint main() { struct Student s; s.roll = 1; return 0; }"),
    ("cpp", CLASS_SRC),
    ("c", "typedef struct Node { int v; struct Node *next; } Node;\nint main() { Node n; n.v = 1; return 0; }"),
    ("c", "struct S { int a int b; };"),
    ("cpp", "class A { int v; public: A(int x); };\nA::A(int x) : v(x) {}"),
]


@pytest.mark.parametrize("lang,src", STRUCT_SOURCES)
def test_trace_invariants_hold_for_structs_and_classes(lang, src):
    r = run(lang, src)
    ev = r["events"]
    pos = [e["token_pos"] for e in ev]
    assert pos == sorted(pos)
    nodes = by_id(r)
    for n in r["nodes"]:
        assert ev[n["step"]]["node"] == n["id"]
        for c in n["children"]:
            assert nodes[c]["step"] < n["step"] and nodes[c]["parent"] == n["id"]
    assert ev[-1]["node"] == r["root"]
    assert ev[-1]["token_pos"] == len(lex(get_language(lang), src)["tokens"])


def test_new_samples_parse_cleanly():
    for lang in ("c", "cpp"):
        for sample in get_language(lang).samples:
            if "error" in sample["name"].lower():
                assert run(lang, sample["code"])["issues"], sample["name"]
            else:
                assert run(lang, sample["code"])["issues"] == [], sample["name"]
