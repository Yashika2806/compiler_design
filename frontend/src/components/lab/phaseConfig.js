export const PHASES = [
  { n: 1, key: 'lexical',   name: 'Lexical Analysis',      short: 'source → tokens',
    soon: '' },
  { n: 2, key: 'syntax',    name: 'Syntax Analysis',       short: 'tokens → parse tree',
    soon: 'Grammar rules applied one by one while the parse tree grows on screen.' },
  { n: 3, key: 'semantic',  name: 'Semantic Analysis',     short: 'meaning & types',
    soon: 'Symbol table filling up, plus type and undeclared-variable errors.' },
  { n: 4, key: 'intermediate',       name: 'Intermediate Code',     short: 'three-address code',
    soon: 'Three-address code generated instruction by instruction.' },
  { n: 5, key: 'optimize',  name: 'Code Optimization',     short: 'faster / smaller',
    soon: 'Before vs after code with every optimization highlighted.' },
  { n: 6, key: 'codegen',   name: 'Code Generation',       short: 'target code',
    soon: 'Final pseudo-assembly produced line by line.' },
];