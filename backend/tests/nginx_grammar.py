"""nginx's configuration grammar, for tests that read the edge templates (ops-03).

nginx refused docker/edge-proxy.production.conf.template because one map entry
was an unquoted regex with spaces in it: nginx ends an unquoted argument at a
space, so the entry became five arguments where ngx_http_map takes exactly two.
Text checks of the template could not see that. These helpers split a
configuration into arguments exactly as nginx does, so a test can check the
argument counts without an nginx binary.
"""

from __future__ import annotations

NGINX_SPACE = " \t\r\n"


def nginx_unescape(raw: str) -> str:
    """Copy one argument the way ngx_conf_read_token does once it has ended.

    ``\\t``, ``\\r`` and ``\\n`` become control characters; ``\\"``, ``\\'``
    and ``\\\\`` lose their backslash; any other backslash is kept.
    """
    out: list[str] = []
    index = 0
    while index < len(raw):
        if raw[index] == "\\" and index + 1 < len(raw):
            following = raw[index + 1]
            if following in "\"'\\":
                index += 1
            elif following in "trn":
                out.append({"t": "\t", "r": "\r", "n": "\n"}[following])
                index += 2
                continue
        out.append(raw[index])
        index += 1
    return "".join(out)


def nginx_statements(text: str) -> list[tuple[list[str], str]]:
    """Split an nginx configuration into statements exactly as nginx does.

    A port of ngx_conf_read_token (src/core/ngx_conf_file.c). Each statement is
    (arguments, terminator): ";" ends a directive, "{" opens a block (its
    arguments are the block's directive) and "}" closes one. An unquoted space,
    tab, CR, LF, ";" or "{" ends an argument; single or double quotes keep
    spaces inside one argument; a backslash protects the next character; "#"
    at the start of an argument comments out the rest of the line. Raises
    ValueError where nginx stops with "unexpected ...".
    """
    statements: list[tuple[list[str], str]] = []
    args: list[str] = []
    need_space = False
    last_space = True
    sharp_comment = False
    variable = False
    quoted = False
    s_quoted = False
    d_quoted = False
    start = 0

    def finish(terminator: str) -> None:
        nonlocal args, need_space, last_space, variable
        statements.append((args, terminator))
        args = []
        need_space = False
        last_space = True
        variable = False

    for position, char in enumerate(text):
        if char == "\n" and sharp_comment:
            sharp_comment = False
        if sharp_comment:
            continue
        if quoted:
            quoted = False
            continue
        if need_space:
            if char in NGINX_SPACE:
                last_space = True
                need_space = False
                continue
            if char in ";{":
                finish(char)
                continue
            if char != ")":
                raise ValueError(f'unexpected "{char}" at offset {position}')
            last_space = True
            need_space = False
        if last_space:
            start = position
            if char in NGINX_SPACE:
                continue
            if char in ";{":
                if not args:
                    raise ValueError(f'unexpected "{char}" at offset {position}')
                finish(char)
                continue
            if char == "}":
                if args:
                    raise ValueError(f'unexpected "}}" at offset {position}')
                finish("}")
                continue
            last_space = False
            if char == "#":
                sharp_comment = True
                last_space = True
            elif char == "\\":
                quoted = True
            elif char == '"':
                start = position + 1
                d_quoted = True
            elif char == "'":
                start = position + 1
                s_quoted = True
            elif char == "$":
                variable = True
            continue
        if char == "{" and variable:
            continue
        variable = False
        if char == "\\":
            quoted = True
            continue
        if char == "$":
            variable = True
            continue
        found = False
        if d_quoted:
            if char == '"':
                d_quoted = False
                need_space = True
                found = True
        elif s_quoted:
            if char == "'":
                s_quoted = False
                need_space = True
                found = True
        elif char in NGINX_SPACE or char in ";{":
            last_space = True
            found = True
        if found:
            args.append(nginx_unescape(text[start:position]))
            if char in ";{":
                finish(char)
    if args or not last_space:
        raise ValueError('unexpected end of file, expecting ";" or "}"')
    return statements


def nginx_map_blocks(statements: list[tuple[list[str], str]]) -> list[list[list[str]]]:
    """The entries of every ``map`` block, each as nginx's argument list."""
    blocks: list[list[list[str]]] = []
    stack: list[list[list[str]] | None] = []
    for args, terminator in statements:
        if terminator == "{":
            entries: list[list[str]] | None = None
            if args[0] == "map":
                entries = []
                blocks.append(entries)
            stack.append(entries)
        elif terminator == "}":
            if not stack:
                raise ValueError('unexpected "}"')
            stack.pop()
        elif stack and (current := stack[-1]) is not None:
            current.append(args)
    if stack:
        raise ValueError('unexpected end of file, expecting "}"')
    return blocks
