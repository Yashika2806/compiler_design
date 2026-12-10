"""
Per-language settings for the C-family lexer.

The scanning ALGORITHM is the same for C and C++ (and later Java), so instead of
writing a separate lexer for each language we keep one lexer and give it a
"language config": which words are keywords, which operators exist, and a sample
program for the UI. Adding a language = adding another config here.

Solidity (smart contracts) is added the same way, so Phase 1 works on contracts.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LanguageConfig:
    id: str
    name: str
    keywords: dict          # word -> group name (shown in the token table)
    literal_words: dict     # words that are literals, e.g. true -> "boolean"
    alt_operators: frozenset  # operators spelled as words, e.g. "and", "not" (C++)
    ops3: frozenset
    ops2: frozenset
    ops1: frozenset
    string_prefixes: frozenset = frozenset({"L", "u", "U", "u8"})
    sample: str = ""
    samples: tuple = ()   # ({"name": ..., "code": ...}, ...) shown in the Examples menu
    notes: str = ""


# ---------------------------------------------------------------- C keywords
_C_GROUPS = {
    "data type": "char double float int long short signed unsigned void _Bool _Complex _Imaginary",
    "type declaration": "struct union enum typedef",
    "control flow": "if else for while do switch case default break continue goto return",
    "storage / qualifier": "auto const extern register static volatile inline restrict _Atomic _Thread_local _Noreturn",
    "other": "sizeof _Alignof _Alignas _Generic _Static_assert",
}

# ------------------------------------------------- extra / changed in C++
_CPP_ONLY_GROUPS = {
    "data type": "bool wchar_t char8_t char16_t char32_t auto",
    "class / OOP": "class this virtual friend public private protected explicit operator mutable",
    "exception handling": "try catch throw noexcept",
    "memory": "new delete",
    "namespace / template": "namespace using template typename concept requires export",
    "cast": "static_cast dynamic_cast const_cast reinterpret_cast",
    "other": ("alignas alignof asm decltype typeid constexpr consteval constinit "
              "static_assert thread_local co_await co_return co_yield"),
}
# These C keywords are NOT keywords in C++ (they would just be identifiers).
_C_ONLY = set("restrict _Bool _Complex _Imaginary _Atomic _Thread_local _Noreturn "
              "_Alignof _Alignas _Generic _Static_assert".split())


def _flatten(groups: dict) -> dict:
    out = {}
    for group, words in groups.items():
        for w in words.split():
            out[w] = group
    return out


C_KEYWORDS = _flatten(_C_GROUPS)
CPP_KEYWORDS = {w: g for w, g in C_KEYWORDS.items() if w not in _C_ONLY}
CPP_KEYWORDS.update(_flatten(_CPP_ONLY_GROUPS))  # `auto` moves to "data type"

# ------------------------------------------------------- Solidity keywords
# uint8 ... uint256, int8 ... int256, bytes1 ... bytes32
_SOL_SIZED_TYPES = " ".join(
    [f"uint{n}" for n in range(8, 257, 8)]
    + [f"int{n}" for n in range(8, 257, 8)]
    + [f"bytes{n}" for n in range(1, 33)]
)
_SOL_GROUPS = {
    "data type": "address bool string bytes mapping int uint fixed ufixed " + _SOL_SIZED_TYPES,
        "contract structure": ("pragma import contract interface library abstract is using struct enum "
                           "event error modifier constructor function fallback receive returns"),
    "visibility": "public private internal external",
    "mutability": "pure view payable constant immutable",
    "storage location": "memory storage calldata",
    "control flow": "if else for while do break continue return try catch revert",
    "other": "emit new delete virtual override indexed anonymous assembly unchecked this super",
    "unit": "wei gwei ether seconds minutes hours days weeks",
}
SOL_KEYWORDS = _flatten(_SOL_GROUPS)

# ----------------------------------------------------------------- operators
_C_OPS3 = frozenset({"<<=", ">>=", "..."})
_C_OPS2 = frozenset({"++", "--", "->", "<<", ">>", "<=", ">=", "==", "!=", "&&", "||",
                     "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^="})
_OPS1 = frozenset("+-*/%=<>!~&|^?:.,;(){}[]")

_CPP_OPS3 = _C_OPS3 | {"->*", "<=>"}
_CPP_OPS2 = _C_OPS2 | {"::", ".*"}

# Solidity: adds ** (power) and => (mapping arrow), has no -> or ::
_SOL_OPS3 = frozenset({"<<=", ">>="})
_SOL_OPS2 = frozenset({"++", "--", "<<", ">>", "<=", ">=", "==", "!=", "&&", "||",
                       "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "**", "=>"})

# --------------------------------------------------------------- sample code
C_SAMPLE = """#include <stdio.h>
#define MAX 10

/* sum of the first MAX even numbers */
int main() {
    int sum = 0;
    float avg = 2.5f;
    for (int i = 1; i <= MAX; i++) {
        sum += i * 2;   // running total
    }
    printf("Sum = %d\\n", sum);
    return 0;
}
"""

CPP_SAMPLE = """#include <iostream>
using namespace std;

bool isEven(int n) {
    return n % 2 == 0;
}

int main() {
    int total = 0;
    for (int i = 1; i <= 5; i++) {
        if (isEven(i)) total += i;
    }
    cout << "Even total: " << total << endl;
    return 0;
}
"""


C_STRUCT_SAMPLE = """#include <stdio.h>

struct Student {
    int roll;
    float marks;
};

int main() {
    struct Student s;
    s.roll = 101;
    s.marks = 87.5f;
    printf("Roll %d, marks %.1f\\n", s.roll, s.marks);
    return 0;
}
"""

C_ERROR_SAMPLE = """int main() {
    int a = 5
    int b = a + ;
    return 0;
}
"""

CPP_CLASS_SAMPLE = """#include <iostream>
using namespace std;

class Account {
private:
    int balance;
public:
    Account(int start) : balance(start) {}
    void deposit(int amount) { balance += amount; }
    int getBalance() const { return balance; }
};

int main() {
    Account acc(100);
    acc.deposit(50);
    cout << "Balance: " << acc.getBalance() << endl;
    return 0;
}
"""

CPP_ERROR_SAMPLE = """int main() {
    int total = 0
    for (int i = 0; i < 3; i++ {
        total += i;
    }
    return total;
}
"""

# ------------------------------------------------------- Solidity samples
SOL_REENTRANCY_SAMPLE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

contract Bank {
    mapping(address => uint256) public balances;

    function deposit() public payable {
        balances[msg.sender] += msg.value;
    }

    function withdraw() public {
        uint256 amount = balances[msg.sender];
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok, "Transfer failed");
        balances[msg.sender] = 0;   // state is updated AFTER the external call
    }
}
"""

SOL_TXORIGIN_SAMPLE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

contract Wallet {
    address public owner;

    constructor() {
        owner = msg.sender;
    }

    function transferTo(address payable to, uint256 amount) public {
        require(tx.origin == owner, "Not owner");
        to.transfer(amount);
    }
}
"""

SOL_SAFE_SAMPLE = """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;

contract SafeBank {
    mapping(address => uint256) public balances;

    function withdraw() public {
        uint256 amount = balances[msg.sender];
        require(amount > 0, "Nothing to withdraw");
        balances[msg.sender] = 0;   // effects first
        (bool ok, ) = msg.sender.call{value: amount}("");   // interaction last
        require(ok, "Transfer failed");
    }
}
"""

SOL_ERROR_SAMPLE = """pragma solidity ^0.8.0;

contract Broken {
    uint256 public total

    function add(uint256 x) public {
        total += x;
    }
}
"""

LANGUAGES = {
    "c": LanguageConfig(
        id="c",
        name="C",
        keywords=C_KEYWORDS,
        literal_words={},
        alt_operators=frozenset(),
        ops3=_C_OPS3,
        ops2=_C_OPS2,
        ops1=_OPS1,
        sample=C_SAMPLE,
        samples=({"name": "Loop and printf", "code": C_SAMPLE},
                 {"name": "Struct (student record)", "code": C_STRUCT_SAMPLE},
                 {"name": "Syntax error demo", "code": C_ERROR_SAMPLE}),
        notes="C11 subset",
    ),
    "cpp": LanguageConfig(
        id="cpp",
        name="C++",
        keywords=CPP_KEYWORDS,
        literal_words={"true": "boolean", "false": "boolean", "nullptr": "null pointer"},
        alt_operators=frozenset({"and", "or", "not", "xor", "bitand", "bitor", "compl",
                                 "and_eq", "or_eq", "xor_eq", "not_eq"}),
        ops3=_CPP_OPS3,
        ops2=_CPP_OPS2,
        ops1=_OPS1,
        sample=CPP_SAMPLE,
        samples=({"name": "Even numbers (cout)", "code": CPP_SAMPLE},
                 {"name": "Class (bank account)", "code": CPP_CLASS_SAMPLE},
                 {"name": "Syntax error demo", "code": CPP_ERROR_SAMPLE}),
        notes="C++17 subset",
    ),
    "solidity": LanguageConfig(
        id="solidity",
        name="Solidity",
        keywords=SOL_KEYWORDS,
        literal_words={"true": "boolean", "false": "boolean"},
        alt_operators=frozenset(),
        ops3=_SOL_OPS3,
        ops2=_SOL_OPS2,
        ops1=_OPS1,
        string_prefixes=frozenset({"hex", "unicode"}),
        sample=SOL_REENTRANCY_SAMPLE,
        samples=({"name": "Reentrancy (vulnerable bank)", "code": SOL_REENTRANCY_SAMPLE},
                 {"name": "tx.origin login (vulnerable)", "code": SOL_TXORIGIN_SAMPLE},
                 {"name": "Safe bank (fixed)", "code": SOL_SAFE_SAMPLE},
                 {"name": "Syntax error demo", "code": SOL_ERROR_SAMPLE}),
        notes="Solidity 0.8 subset",
    ),
}


def get_language(lang_id: str) -> LanguageConfig:
    try:
        return LANGUAGES[lang_id.lower()]
    except KeyError:
        raise ValueError(f"Unsupported language '{lang_id}'. Available: {', '.join(LANGUAGES)}")