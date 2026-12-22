from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterator, Literal


class FormulaSyntaxError(ValueError):
    """Raised when a report formula is outside the frozen formula grammar."""


@dataclass(frozen=True, slots=True)
class IntLiteral:
    value: int


@dataclass(frozen=True, slots=True)
class StringLiteral:
    value: str


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    args: tuple["FormulaNode", ...]


@dataclass(frozen=True, slots=True)
class UnaryOp:
    op: Literal["+", "-"]
    operand: "FormulaNode"


@dataclass(frozen=True, slots=True)
class BinaryOp:
    op: Literal["+", "-", "*", "/"]
    left: "FormulaNode"
    right: "FormulaNode"


FormulaNode = IntLiteral | StringLiteral | Call | UnaryOp | BinaryOp

_TOKEN_RE = re.compile(
    r"""
    (?P<space>\s+)
    | (?P<int>[0-9]+)
    | (?P<string>"(?:[^"\\]|\\.)*")
    | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<symbol>[+\-*/(),])
    """,
    re.VERBOSE,
)


@dataclass(frozen=True, slots=True)
class _Token:
    kind: str
    text: str
    position: int


def _tokenize(source: str) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    while position < len(source):
        match = _TOKEN_RE.match(source, position)
        if match is None:
            raise FormulaSyntaxError(
                f"unexpected character {source[position]!r} at position {position}"
            )
        kind = match.lastgroup
        assert kind is not None
        text = match.group()
        if kind != "space":
            tokens.append(_Token(kind, text, position))
        position = match.end()
    tokens.append(_Token("eof", "", len(source)))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens = tokens
        self.index = 0

    @property
    def current(self) -> _Token:
        return self.tokens[self.index]

    def consume(self, kind: str | None = None, text: str | None = None) -> _Token:
        token = self.current
        if kind is not None and token.kind != kind:
            raise FormulaSyntaxError(
                f"expected {kind} at position {token.position}, got {token.text!r}"
            )
        if text is not None and token.text != text:
            raise FormulaSyntaxError(
                f"expected {text!r} at position {token.position}, got {token.text!r}"
            )
        self.index += 1
        return token

    def parse(self) -> FormulaNode:
        expression = self.expression()
        self.consume("eof")
        return expression

    def expression(self) -> FormulaNode:
        node = self.term()
        while self.current.kind == "symbol" and self.current.text in ("+", "-"):
            op = self.consume().text
            node = BinaryOp(op, node, self.term())  # type: ignore[arg-type]
        return node

    def term(self) -> FormulaNode:
        node = self.factor()
        while self.current.kind == "symbol" and self.current.text in ("*", "/"):
            op = self.consume().text
            node = BinaryOp(op, node, self.factor())  # type: ignore[arg-type]
        return node

    def factor(self) -> FormulaNode:
        if self.current.kind == "symbol" and self.current.text in ("+", "-"):
            op = self.consume().text
            return UnaryOp(op, self.factor())  # type: ignore[arg-type]
        return self.primary()

    def primary(self) -> FormulaNode:
        token = self.current
        if token.kind == "int":
            self.consume()
            return IntLiteral(int(token.text))
        if token.kind == "symbol" and token.text == "(":
            self.consume()
            expression = self.expression()
            self.consume("symbol", ")")
            return expression
        if token.kind == "ident":
            name = self.consume().text
            self.consume("symbol", "(")
            args: list[FormulaNode] = []
            if not (self.current.kind == "symbol" and self.current.text == ")"):
                while True:
                    if self.current.kind == "string":
                        args.append(StringLiteral(json.loads(self.consume().text)))
                    elif self.current.kind == "int":
                        args.append(IntLiteral(int(self.consume().text)))
                    else:
                        raise FormulaSyntaxError(
                            f"function arguments must be string or integer literals at position {self.current.position}"
                        )
                    if self.current.kind == "symbol" and self.current.text == ",":
                        self.consume()
                        continue
                    break
            self.consume("symbol", ")")
            return Call(name, tuple(args))
        raise FormulaSyntaxError(
            f"expected integer, function call or '(' at position {token.position}"
        )


def parse_formula(source: str) -> FormulaNode:
    """Parse the frozen, side-effect-free report formula grammar."""
    if not isinstance(source, str) or not source.strip():
        raise FormulaSyntaxError("formula must be a non-empty string")
    return _Parser(_tokenize(source)).parse()


def referenced_calls(node: FormulaNode) -> Iterator[Call]:
    if isinstance(node, Call):
        yield node
        for argument in node.args:
            yield from referenced_calls(argument)
    elif isinstance(node, UnaryOp):
        yield from referenced_calls(node.operand)
    elif isinstance(node, BinaryOp):
        yield from referenced_calls(node.left)
        yield from referenced_calls(node.right)
