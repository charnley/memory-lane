"""Generate bash and zsh shell completion scripts from the CLI parser tree.

Introspects ``argparse.ArgumentParser`` directly so new feature packages,
subcommands, flags, and choices are automatically included.
"""

import argparse
import re
from pathlib import Path
from typing import Any, Callable

SHELLS = ("bash", "zsh")

_FLAG_ONLY_ACTIONS = (
    argparse._StoreTrueAction,
    argparse._StoreFalseAction,
    argparse._StoreConstAction,
    argparse._HelpAction,
    argparse._VersionAction,
    argparse._CountAction,
)

_REPEATABLE_ACTIONS = (
    argparse._AppendAction,
    argparse._AppendConstAction,
    argparse._CountAction,
)


def _subparsers_action(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    return None


def _subcommand_helps(action: argparse._SubParsersAction) -> dict[str, str]:
    helps: dict[str, str] = {}
    for choice_action in getattr(action, "_choices_actions", ()):
        name = getattr(choice_action, "dest", "")
        text = getattr(choice_action, "help", "") or ""
        if name:
            helps[name] = text
    return helps


def _clean_text(text: str | None) -> str:
    if not text or text is argparse.SUPPRESS:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _zsh_escape_single(text: str) -> str:
    return text.replace("'", "'\\''")


def _zsh_escape_desc(text: str | None) -> str:
    text = _clean_text(text)
    text = text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    return _zsh_escape_single(text)


def _takes_value(action: argparse.Action) -> bool:
    return not isinstance(action, _FLAG_ONLY_ACTIONS)


def _iter_options(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    return [
        action
        for action in parser._actions
        if action.option_strings and action.help is not argparse.SUPPRESS
    ]


def _iter_positionals(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    return [
        action
        for action in parser._actions
        if not action.option_strings
        and not isinstance(action, argparse._SubParsersAction)
        and action.help is not argparse.SUPPRESS
    ]


def _bash_collect_nodes(
    parser: argparse.ArgumentParser,
    path: tuple[str, ...],
    nodes: list[tuple[tuple[str, ...], argparse.ArgumentParser]],
    value_flags: set[str],
) -> None:
    nodes.append((path, parser))
    for action in _iter_options(parser):
        if _takes_value(action):
            value_flags.update(action.option_strings)
    sub = _subparsers_action(parser)
    if sub is not None:
        for name, child in sub.choices.items():
            _bash_collect_nodes(child, (*path, name), nodes, value_flags)


def generate_bash_completion(parser: argparse.ArgumentParser) -> str:
    """Return a bash completion script for *parser*."""
    prog = parser.prog
    func_name = f"_{re.sub(r'[^a-zA-Z0-9_]', '_', prog)}_completions"

    nodes: list[tuple[tuple[str, ...], argparse.ArgumentParser]] = []
    value_flags: set[str] = set()
    _bash_collect_nodes(parser, (), nodes, value_flags)

    # Build subcommand transition rules so positional args do not alter cmd_path.
    transitions: list[str] = []
    for path, node in nodes:
        sub = _subparsers_action(node)
        if sub is None or not sub.choices:
            continue
        path_key = " ".join(path)
        pattern = "|".join(sub.choices)
        next_expr = '"$word"' if not path else f'"{path_key} $word"'
        transitions.append(
            f'            "{path_key}")\n'
            f'                case "$word" in\n'
            f"                    {pattern}) cmd_path={next_expr} ;;\n"
            f"                esac\n"
            f"                ;;"
        )

    value_flags_case = "|".join(sorted(value_flags))

    # Build per-node completion cases.
    cases: list[str] = []
    for path, node in nodes:
        path_key = " ".join(path)
        sub = _subparsers_action(node)
        options = _iter_options(node)
        all_flags = " ".join(opt for action in options for opt in action.option_strings)

        prev_branches: list[str] = []
        for action in options:
            if not _takes_value(action):
                continue
            flag_pat = "|".join(action.option_strings)
            if action.choices:
                words = " ".join(str(c) for c in action.choices)
                prev_branches.append(
                    f"                {flag_pat})\n"
                    f'                    COMPREPLY=( $(compgen -W "{words}" -- "$cur") )\n'
                    f"                    return\n"
                    f"                    ;;"
                )
            elif action.type is Path:
                prev_branches.append(
                    f"                {flag_pat})\n"
                    f'                    COMPREPLY=( $(compgen -f -- "$cur") )\n'
                    f"                    return\n"
                    f"                    ;;"
                )

        body_lines: list[str] = []
        if prev_branches:
            body_lines.append('            case "$prev" in')
            body_lines.extend(prev_branches)
            body_lines.append("            esac")

        if sub is not None and sub.choices:
            sub_words = " ".join(sub.choices)
            non_flag_reply = f'COMPREPLY=( $(compgen -W "{sub_words}" -- "$cur") )'
        else:
            pos_choices = [
                str(c)
                for action in _iter_positionals(node)
                if action.choices
                for c in action.choices
            ]
            if pos_choices:
                words = " ".join(pos_choices)
                non_flag_reply = f'COMPREPLY=( $(compgen -W "{words}" -- "$cur") )'
            else:
                non_flag_reply = 'COMPREPLY=( $(compgen -f -- "$cur") )'

        body_lines.extend(
            [
                '            if [[ "$cur" == -* ]]; then',
                f'                COMPREPLY=( $(compgen -W "{all_flags}" -- "$cur") )',
                "            else",
                f"                {non_flag_reply}",
                "            fi",
            ]
        )

        cases.append(f'        "{path_key}")\n' + "\n".join(body_lines) + "\n            ;;")

    skip_block = ""
    if value_flags_case:
        skip_block = (
            f"            {value_flags_case})\n"
            f"                ((i += 2))\n"
            f"                continue\n"
            f"                ;;\n"
        )

    lines = [
        f"# Bash completion for {prog}",
        f'# Enable with: eval "$({prog} completion bash)"',
        "",
        f"{func_name}() {{",
        '    local cur="${COMP_WORDS[COMP_CWORD]}"',
        '    local prev="${COMP_WORDS[COMP_CWORD-1]}"',
        '    local cmd_path=""',
        "    local i=1",
        "    while [[ $i -lt $COMP_CWORD ]]; do",
        '        local word="${COMP_WORDS[$i]}"',
        '        case "$word" in',
        skip_block.rstrip("\n"),
        "            -*)",
        "                ((i += 1))",
        "                continue",
        "                ;;",
        "        esac",
        '        case "$cmd_path" in',
        *transitions,
        "        esac",
        "        ((i += 1))",
        "    done",
        "",
        '    case "$cmd_path" in',
        *cases,
        "    esac",
        "}",
        f"complete -o default -F {func_name} {prog}",
    ]
    return "\n".join(line for line in lines if line is not None) + "\n"


def _zsh_option_spec(action: argparse.Action) -> str:
    opts = list(action.option_strings)
    desc = _zsh_escape_desc(action.help)
    repeatable = isinstance(action, _REPEATABLE_ACTIONS)

    value_suffix = ""
    if _takes_value(action):
        metavar = _zsh_escape_single(str(action.metavar or action.dest))
        if action.choices:
            choices = " ".join(_zsh_escape_single(str(c)) for c in action.choices)
            value_suffix = f":{metavar}:({choices})"
        elif action.type is Path:
            value_suffix = f":{metavar}:_files"
        else:
            value_suffix = f":{metavar}:"

    if len(opts) == 1:
        prefix = "*" if repeatable else ""
        return f"'{prefix}{opts[0]}[{desc}]{value_suffix}'"

    opt_list = " ".join(opts)
    opt_brace = ",".join(opts)
    if repeatable:
        return f"'*'{{{opt_brace}}}'[{desc}]{value_suffix}'"
    return f"'({opt_list})'{{{opt_brace}}}'[{desc}]{value_suffix}'"


def _zsh_func_name(prog: str, path: tuple[str, ...]) -> str:
    parts = [prog, *path]
    return "_" + "_".join(re.sub(r"[^a-zA-Z0-9_]", "_", part) for part in parts)


def _zsh_generate_func(
    prog: str,
    path: tuple[str, ...],
    parser: argparse.ArgumentParser,
    funcs: list[str],
) -> None:
    func_name = _zsh_func_name(prog, path)
    sub = _subparsers_action(parser)
    opt_specs = [_zsh_option_spec(action) for action in _iter_options(parser)]

    if sub is not None and sub.choices:
        helps = _subcommand_helps(sub)
        cmd_entries = []
        dispatch_entries = []
        for name, child in sub.choices.items():
            child_func = _zsh_func_name(prog, (*path, name))
            help_text = _zsh_escape_single(_clean_text(helps.get(name, "")))
            cmd_entries.append(f"        '{name}:{help_text}'")
            dispatch_entries.append(f"                {name}) {child_func} ;;")
            _zsh_generate_func(prog, (*path, name), child, funcs)

        arg_lines = [*opt_specs, "'1:command:->cmd'", "'*::arg:->args'"]
        args_block = " \\\n        ".join(arg_lines)
        label = " ".join((prog, *path))
        funcs.append(
            "\n".join(
                [
                    f"{func_name}() {{",
                    "    local state line",
                    "    local -a commands",
                    "    commands=(",
                    *cmd_entries,
                    "    )",
                    f"    _arguments -C \\\n        {args_block}",
                    "",
                    '    case "$state" in',
                    "        cmd)",
                    f"            _describe -t commands '{label} command' commands",
                    "            ;;",
                    "        args)",
                    '            case "$words[1]" in',
                    *dispatch_entries,
                    "            esac",
                    "            ;;",
                    "    esac",
                    "}",
                ]
            )
        )
    else:
        pos_specs: list[str] = []
        for action in _iter_positionals(parser):
            metavar = _zsh_escape_single(str(action.metavar or action.dest))
            prefix = "*" if action.nargs in ("*", "+") else ""
            if action.choices:
                choices = " ".join(_zsh_escape_single(str(c)) for c in action.choices)
                pos_specs.append(f"'{prefix}:{metavar}:({choices})'")
            else:
                pos_specs.append(f"'{prefix}:{metavar}:_files'")

        arg_lines = [*opt_specs, *pos_specs]
        args_block = " \\\n        ".join(arg_lines)
        funcs.append(f"{func_name}() {{\n    _arguments \\\n        {args_block}\n}}")


def generate_zsh_completion(parser: argparse.ArgumentParser) -> str:
    """Return a zsh completion script for *parser*."""
    prog = parser.prog
    root_func = _zsh_func_name(prog, ())
    funcs: list[str] = []
    _zsh_generate_func(prog, (), parser, funcs)

    lines = [
        f"#compdef {prog}",
        f"# Zsh completion for {prog}",
        f'# Enable with: eval "$({prog} completion zsh)"',
        "",
        *funcs,
        "",
        f'if [[ "${{funcstack[1]-}}" == "{root_func}" ]]; then',
        f'    {root_func} "$@"',
        "elif (( $+functions[compdef] )); then",
        f"    compdef {root_func} {prog}",
        "fi",
    ]
    return "\n".join(lines) + "\n"


def register_subcommands(
    subparsers: Any,
    *,
    build_root_parser: Callable[[], argparse.ArgumentParser],
    add_common_args: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Register ``memory-lane completion {bash,zsh}`` on the root CLI parser."""
    completion_parser = subparsers.add_parser(
        "completion",
        help="Generate shell completion script for bash or zsh",
        description=(
            "Print a shell completion script to stdout. "
            'Enable with: eval "$(memory-lane completion zsh)" '
            'or eval "$(memory-lane completion bash)".'
        ),
    )
    completion_parser.add_argument(
        "shell",
        choices=SHELLS,
        help="Target shell (bash or zsh)",
    )
    add_common_args(completion_parser)

    def _run(args: argparse.Namespace) -> int:
        root = build_root_parser()
        if args.shell == "bash":
            print(generate_bash_completion(root), end="")
        else:
            print(generate_zsh_completion(root), end="")
        return 0

    completion_parser.set_defaults(func=_run)
