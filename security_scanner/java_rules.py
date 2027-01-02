"""Local Java syntax checks inside the resource-limited worker."""
import re
from security_scanner.limits import MAX_BYTES

CREDENTIAL = re.compile(
    rb"(?:password|passwd|pwd|secret(?:_?key)?|api_?key|token|private_?key|access_?key)$", re.I
)
SQL = {"execute", "executeQuery", "executeUpdate", "executeLargeUpdate", "addBatch",
       "prepareStatement", "prepareCall", "query", "queryForObject", "queryForList",
       "update", "createNativeQuery"}
COMMENTS = {"line_comment", "block_comment"}


def parts(node):
    return [c for c in node.named_children if c.type not in COMMENTS] if node else []


def unwrap(node):
    while node and node.type in ("parenthesized_expression", "cast_expression"):
        node = parts(node)[-1]
    return node


def dynamic(node):
    node = unwrap(node)
    return node is not None and node.type not in {
        "string_literal", "character_literal", "null_literal", "true", "false",
        "decimal_integer_literal", "decimal_floating_point_literal"
    }


def java_space(source, pos, end):
    """Byte width of Java indentation whitespace, without decoding source text."""
    if source[pos] in (9, 12, 32):
        return 1
    if pos + 3 <= end:
        a, b, c = source[pos], source[pos + 1], source[pos + 2]
        if ((a, b, c) in ((0xe1, 0x9a, 0x80), (0xe2, 0x81, 0x9f), (0xe3, 0x80, 0x80))
                or a == 0xe2 and b == 0x80 and (0x80 <= c <= 0x86 or 0x88 <= c <= 0x8a
                                                 or c in (0xa8, 0xa9))):
            return 3
    return 0


def nonempty(node, source):
    node = unwrap(node)
    if not node or node.type != "string_literal":
        return False
    if node.child(0).type != '"""':
        return node.end_byte - node.start_byte > 2
    # Inspect a view of the existing bounded source. A text block's opening
    # line terminator is syntax. Subsequent blank lines contribute a newline,
    # unless a trailing backslash joins the line to the next one.
    start, end = node.start_byte + 3, node.end_byte - 3
    while start < end and source[start] in (32, 9, 12):
        start += 1
    if start < end and source[start] == 13:
        start += 1
    if start < end and source[start] == 10:
        start += 1
    # The closing delimiter participates in determining incidental indent
    # when it is preceded only by whitespace on its line.
    line = start
    indent = None
    while line < end:
        stop = line
        while stop < end and source[stop] not in (10, 13):
            stop += 1
        first = line
        width = 0
        while first < stop:
            step = java_space(source, first, stop)
            if not step:
                break
            first += step
            width += 1
        if first < stop or stop == end:
            indent = width if indent is None else min(indent, width)
        line = stop + 1
        if stop < end and source[stop] == 13 and line < end and source[line] == 10:
            line += 1
    if end == start or source[end - 1] in (10, 13):
        indent = 0
    indent = indent or 0
    line = start
    while line < end:
        stop = line
        while stop < end and source[stop] not in (10, 13):
            stop += 1
        cursor = line
        last = line
        while cursor < stop:
            step = java_space(source, cursor, stop)
            if step:
                cursor += step
            else:
                cursor += 1
                last = cursor
        slashes = last
        while slashes > line and source[slashes - 1] == 92:
            slashes -= 1
        continued = stop < end and (last - slashes) % 2 == 1
        first = line
        width = 0
        while first < slashes:
            step = java_space(source, first, slashes)
            if not step:
                break
            first += step
            width += 1
        if continued and width > indent:
            return True
        if slashes > first or last - slashes > (1 if continued else 0):
            return True
        if stop < end and not continued:
            return True
        line = stop + 1
        if stop < end and source[stop] == 13 and line < end and source[line] == 10:
            line += 1
    return False


def call(node, name):
    return (node is not None and node.type == "method_invocation"
            and identifier(node.child_by_field_name("name")) == name)


def identifier(node):
    if not node or node.end_byte - node.start_byte > 128:
        return ""
    if node.type in ("identifier", "type_identifier", "scoped_type_identifier",
                     "scoped_identifier", "field_access"):
        return node.text.rsplit(b".", 1)[-1].decode("utf-8")
    return ""


DYNAMIC = object()
UNSUPPORTED = object()


def constant(node):
    """Interpret a small Java string constant, with distinct unknown states."""
    node = unwrap(node)
    if not node or node.type != "string_literal":
        return DYNAMIC
    if node.end_byte - node.start_byte > MAX_BYTES:
        return UNSUPPORTED
    try:
        text = node.text.decode("utf-8")
        # Unicode escapes that alter lexical delimiters need Java's
        # pre-lexing pass, which the syntax tree does not provide.
        def unicode_escape(match):
            char = chr(int(match.group(1), 16))
            if char in ('"', "\\", "\r", "\n") or 0xd800 <= ord(char) <= 0xdfff:
                raise ValueError
            return char
        if re.search(r"\\\\+u+[0-9a-fA-F]{4}", text):
            return UNSUPPORTED
        text = re.sub(r"\\u+([0-9a-fA-F]{4})", unicode_escape, text)
        if text.startswith('"""'):
            body = text[3:-3].replace("\r\n", "\n").replace("\r", "\n")
            body = body[body.index("\n") + 1:]
            lines = body.split("\n")
            def whitespace(ch):
                return ch in " \t\f" or ord(ch) in (0x1680, 0x205f, 0x3000, 0x2028, 0x2029) or 0x2000 <= ord(ch) <= 0x2006 or 0x2008 <= ord(ch) <= 0x200a
            def leading(line):
                return next((i for i, ch in enumerate(line) if not whitespace(ch)), len(line))
            widths = [leading(line) for line in lines[:-1] if leading(line) < len(line)]
            widths.append(leading(lines[-1]))
            indent = min(widths)
            body = "\n".join(line[min(indent, leading(line)):].rstrip(" \t\f\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2008\u2009\u200a\u2028\u2029\u205f\u3000") for line in lines)
        else:
            body = text[1:-1]
        escapes = {"b": "\b", "t": "\t", "n": "\n", "f": "\f",
                   "r": "\r", "s": " ", '"': '"', "'": "'", "\\": "\\"}
        out = []
        i = 0
        while i < len(body):
            if body[i] != "\\":
                out.append(body[i])
                i += 1
                continue
            i += 1
            if i == len(body):
                return UNSUPPORTED
            ch = body[i]
            if ch == "\n" and text.startswith('"""'):
                i += 1
            elif ch in escapes:
                out.append(escapes[ch])
                i += 1
            elif ch in "01234567":
                limit = 3 if ch in "0123" else 2
                end = i + 1
                while end < len(body) and end - i < limit and body[end] in "01234567":
                    end += 1
                out.append(chr(int(body[i:end], 8)))
                i = end
            else:
                return UNSUPPORTED
        return "".join(out).lower().encode("utf-8")
    except (ValueError, UnicodeError):
        return UNSUPPORTED


def disables_csrf(arg):
    if not arg:
        return False
    if arg.type == "method_reference":
        return identifier(parts(arg)[-1]) == "disable"
    if arg.type == "lambda_expression":
        body = arg.child_by_field_name("body")
        return call(body, "disable")
    return False


class Detector:
    def __init__(self, source):
        self.source = memoryview(source)
        self.matches = {}
        self.repeated = set()

    def flag(self, rule, node):
        key = (node.start_point.row + 1, "JAVA-" + rule)
        if key in self.matches:
            self.repeated.add(key)
        self.matches[key] = 0

    def visit(self, node):
        field = node.child_by_field_name
        if node.type in ("variable_declarator", "assignment_expression"):
            key = field("name") or field("left")
            value = field("value") or field("right")
            if key and nonempty(value, self.source) and CREDENTIAL.search(self.source[key.start_byte:key.end_byte]):
                self.flag("SECRET", node)
        elif node.type in ("marker_annotation", "annotation"):
            if identifier(field("name")) == "PermitAll":
                self.flag("AUTH", node)
        elif node.type in ("method_invocation", "object_creation_expression"):
            obj = field("object")
            owner = identifier(obj)
            name = identifier(field("name"))
            created = identifier(field("type"))
            args = parts(field("arguments"))
            first = unwrap(args[0]) if args else None
            if created:
                if created in ("File", "FileInputStream", "FileOutputStream", "RandomAccessFile"):
                    if any(dynamic(arg) for arg in args[:2 if created == "File" else 1]):
                        self.flag("PATH", node)
                elif created == "URL" and dynamic(first):
                    self.flag("SSRF", node)
                elif created == "ProcessBuilder" and (dynamic(first) or (
                        constant(first) in (b"sh", b"bash", b"/bin/sh", b"/bin/bash", b"cmd.exe", UNSUPPORTED)
                        and any(dynamic(arg) for arg in args[1:]))):
                    self.flag("CMD", node)
                elif created == "ObjectInputStream":
                    self.flag("DESERIALIZE", node)
                return

            if name in SQL and first and (
                    first.type == "binary_expression" and first.child_by_field_name("operator").type == "+"
                    or call(first, "format") or call(first, "formatted")):
                self.flag("SQL", node)
            if name == "permitAll" and call(obj, "anyRequest"):
                self.flag("AUTH", node)
            if (name in ("setPassword", "setApiKey", "setClientSecret") and nonempty(first, self.source)
                    or owner == "DriverManager" and name == "getConnection" and len(args) == 3
                    and nonempty(args[2], self.source)):
                self.flag("SECRET", node)
            if owner == "MessageDigest" and name == "getInstance" and constant(first) in (
                    b"md5", b"sha", b"sha1", b"sha-1", UNSUPPORTED):
                self.flag("HASH", node)
            if (name == "disable" and call(obj, "csrf")
                    or name == "csrf" and disables_csrf(first)):
                self.flag("CSRF", node)
            if ((owner == "JWT" and name == "decode") or name in ("parseClaimsJwt", "parseUnsecuredClaims")
                    or owner == "Algorithm" and name == "none"):
                self.flag("JWT", node)
            if (name in ("setHostnameVerifier", "setDefaultHostnameVerifier") and first
                    and first.type == "lambda_expression" and first.child_by_field_name("body").type == "true"):
                self.flag("CONFIG", node)
            if name == "eval" and dynamic(first):
                self.flag("EXEC", node)
            if name == "exec" and (call(obj, "getRuntime") or owner == "runtime") and dynamic(first):
                self.flag("CMD", node)
            if name in ("readObject", "readUnshared") and not args:
                self.flag("DESERIALIZE", node)
            if name in ("write", "print", "println") and call(obj, "getWriter") and dynamic(first):
                self.flag("XSS", node)
            if (name in ("getForObject", "getForEntity", "postForObject", "postForEntity",
                         "exchange", "uri") and dynamic(first)):
                self.flag("SSRF", node)
            if ((owner, name) in (("Paths", "get"), ("Path", "of")) and any(map(dynamic, args))
                    or name == "resolve" and dynamic(first)):
                self.flag("PATH", node)
