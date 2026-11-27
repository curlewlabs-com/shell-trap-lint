"""The base both forms are judged on, so neither form imports the other.

Each form's judge takes from here what it shares with the other: the shfmt
toolchain both read through, with the AST shapes derived from it at run time;
a finding; reading a file up to where a form's own judgment starts, which
refuses what neither can read; the test form's completion check, which the
script form also accepts; and running one form's judge over a list of files.
What each form requires of a trap is its own module's: test_form.py and
script_form.py.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import override

from shell_trap_lint.shell_reach import single_definitions
from shell_trap_lint.shfmt_ast import (
    Node,
    ShellParseError,
    ShfmtUnavailable,
    UnreadableCommand,
    builtin_args,
    call_args,
    calls,
    is_node,
    line_of,
    list_member,
    literal_word,
    node_member,
    parse_shell,
    special_quote_line,
    strip_positions,
    walk,
    word_kind,
)

# The test form's completion check, which the script form also accepts;
# derive_toolchain reads its AST from shfmt.
CANONICAL_CHECK = '[ "$SUITE_COMPLETE" = 1 ] || exit 1'

HANDLER_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

SPECIAL_QUOTE_MSG = (
    "{where} uses a `$\"...\"` or `$'...'` string ({line}), which bash rewrites "
    "before the command runs - translating the first for the locale, decoding "
    "the second's escapes - so this gate cannot read what it runs. Write it as "
    "a plain quoted string."
)

Reporter = Callable[[int, str, str], "Finding"]


class ToolchainError(Exception):
    """shfmt is missing or its AST lost a shape this gate derives at run time."""


@dataclass(frozen=True)
class Finding:
    """One reported trap. `kind` is `rm` (a status-publishing `rm`),
    `completion` (no completion check), `lifecycle` (the check without the
    sentinel's assignments), or `unreadable` (fail-closed: this gate could not
    judge the trap)."""

    path: str
    line: int
    kind: str
    message: str

    @override
    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def ends_with_check(statements_holder: object, canon: object) -> bool:
    if not is_node(statements_holder):
        return False
    statements = list_member(statements_holder, "Stmts")
    return bool(statements) and strip_positions(statements[-1]) == canon


def completing_handlers(tree: Node, canon: object) -> dict[str, bool]:
    """Which single top-level functions end with the completion check
    themselves. Direct only: a handler that delegates the check is reported,
    the safe direction. A brace body only, since an `exit` in a subshell body
    leaves the subshell."""
    single, _ = single_definitions(tree)
    done: dict[str, bool] = {}
    for name, node in single.items():
        body = node_member(node_member(node, "Body"), "Cmd")
        done[name] = body.get("Type") == "Block" and ends_with_check(body, canon)
    return done


# The statement keys that say where it sits, not how it runs.
_BARE_STATEMENT = frozenset({"Pos", "End", "Position", "Comments", "Cmd", "Semicolon"})


def plain_value(statement: Node, name: str) -> str | None:
    """The value a top-level statement assigns to the sentinel `name`, when it is a
    plain assignment that runs in this shell with nothing around it. Any
    other statement key fails closed: bash assigns before it expands a
    redirection, so `SUITE_COMPLETE=1 >"$UNSET"` aborts with the 1 already
    set, and `&`, `!` or a coprocess change where or how it runs."""
    command = node_member(statement, "Cmd")
    if command.get("Type") != "CallExpr" or any(
        value for key, value in statement.items() if key not in _BARE_STATEMENT
    ):
        return None
    assigns = list_member(command, "Assigns")
    if call_args(command) or len(assigns) != 1:
        return None
    assign = assigns[0]
    if node_member(assign, "Name").get("Value") != name:
        return None
    if assign.get("Append") or assign.get("Index") or assign.get("Array"):
        return None
    return literal_word(assign.get("Value"))


@dataclass(frozen=True)
class Toolchain:
    shfmt: str
    or_op: object
    canon: object


def derive_toolchain(shfmt: str = "shfmt") -> Toolchain:
    """The AST shapes this gate compares against, read from shfmt itself.

    A hardcoded `||` constant that stopped matching would mark every `rm`
    guarded, and the type is not ours to assume: shfmt emitted `12` through
    v3.13.1 and `"||"` from v3.14.0. The canonical check parsed here moves with
    any upgrade that reshapes the AST. Failing to derive either stops the gate,
    since a constant that matches nothing checks nothing."""
    try:
        or_tree = parse_shell("a || b\n", shfmt)
        canon_tree = parse_shell(CANONICAL_CHECK + "\n", shfmt)
    except ShfmtUnavailable as error:
        raise ToolchainError(str(error)) from error
    except ShellParseError as error:
        raise ToolchainError(f"shfmt rejected a known snippet: {error}") from error
    binary = next(
        (node for node in walk(or_tree) if node.get("Type") == "BinaryCmd"), None
    )
    if binary is None or binary.get("Op") is None:
        raise ToolchainError("could not read shfmt AST for the || operator")
    statements = list_member(canon_tree, "Stmts")
    if not statements:
        raise ToolchainError("could not read shfmt AST for the completion check")
    return Toolchain(shfmt, binary["Op"], strip_positions(statements[0]))


def parse_file(
    path: str, text: str, tools: Toolchain, found: Reporter
) -> Node | Finding:
    try:
        tree = parse_shell(text, tools.shfmt)
    except ShellParseError as error:
        return found(
            0,
            "unreadable",
            f"shfmt could not parse this file ({error}), so its cleanup traps were "
            "not checked.",
        )
    special = special_quote_line(tree)
    if special is not None:
        return found(
            special,
            "unreadable",
            SPECIAL_QUOTE_MSG.format(where="This file", line=f"line {special}"),
        )
    rebinding = rebinding_line(tree)
    if rebinding is not None:
        line, what = rebinding
        return found(line, "unreadable", REBINDING_MSG.format(what=f"file {what}"))
    return tree


# The commands this gate reads by name - the forms' `exit` and `[`, the
# wrappers it reads through, and what can end a trap early. A function of one
# of these names runs in place of the builtin, so the forms would read as
# written and do something else.
READ_BY_NAME = frozenset(
    {
        "[",
        "test",
        "exit",
        "return",
        "exec",
        "eval",
        "source",
        ".",
        "trap",
        "command",
        "builtin",
        "env",
        "rm",
    }
)
REBINDING_MSG = (
    "This {what}, which changes what a command name runs before this "
    "gate's reading of it applies, so its traps were not checked. Remove it."
)


def rebinding_line(tree: Node) -> tuple[int, str] | None:
    """The first place a file rebinds a command name this gate reads: an
    alias definition, which the shell expands before it parses and shfmt does
    not, or a function named for a command in READ_BY_NAME."""
    for node in walk(tree):
        if node.get("Type") == "FuncDecl":
            name = str(node_member(node, "Name").get("Value", ""))
            if name in READ_BY_NAME:
                return line_of(node), f"defines a function named `{name}`"
    for call in calls(tree):
        try:
            rest = builtin_args(call_args(call), "alias")
        except UnreadableCommand:
            continue
        if rest is None:
            continue
        if any(word_kind(word) != "static" for word in rest):
            return line_of(call), "runs `alias` on an operand decided at run time"
        if any("=" in literal_word(word) for word in rest):
            return line_of(call), "defines an alias"
    return None


Judge = Callable[[str, str, Toolchain], list[Finding]]


def check_files(
    root: Path, files: Sequence[str], tools: Toolchain, judge: Judge
) -> list[Finding]:
    """Every finding across `files`, paths relative to `root`, each judged by
    `judge`, one form's judge. A file that cannot be read is reported, never
    skipped."""
    findings: list[Finding] = []
    for path in files:
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            findings.append(
                Finding(
                    path,
                    0,
                    "unreadable",
                    f"could not read this file ({error}), so its cleanup traps "
                    "were not checked.",
                )
            )
            continue
        # An AST this gate does not expect raises from here with its traceback:
        # the gate is wrong, and a finding would hide which part.
        findings.extend(judge(path, text, tools))
    return findings
