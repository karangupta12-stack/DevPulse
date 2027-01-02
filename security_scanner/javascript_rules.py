"""Syntactic JavaScript-family patterns. Submitted text never leaves this process."""
import re

SECRET = re.compile(r"(?:password|passwd|secret|api_?key|access_?token|private_?key)$", re.I)


class Detector:
    def __init__(self, source):
        self.source = source
        self.matches = {}
        self.repeated = set()

    def text(self, node):
        if node is None or node.end_byte - node.start_byte > 256:
            return ""
        return self.source[node.start_byte:node.end_byte].decode("utf-8", "replace")

    def name(self, node):
        if node is None:
            return ""
        if node.type in ("identifier", "property_identifier", "shorthand_property_identifier"):
            return self.text(node)
        if node.type == "member_expression":
            return self.name(node.child_by_field_name("object")) + "." + self.name(node.child_by_field_name("property"))
        return ""

    def literal(self, node):
        if node is not None and node.type == "string":
            return self.text(node)[1:-1]
        return None

    def credential_literal(self, node):
        # Count source bytes without extracting or decoding credential contents.
        # Template substitutions are dynamic and are not literal credentials.
        return (node is not None and node.type in ("string", "template_string")
                and node.end_byte - node.start_byte > 2
                and (node.type != "template_string"
                     or not any(c.type == "template_substitution" for c in node.named_children)))

    def credential_name(self, node):
        if node is not None and node.type == "member_expression":
            node = node.child_by_field_name("property")
        if node is None or node.type not in ("identifier", "property_identifier", "string"):
            return False
        start, end = node.start_byte, node.end_byte
        if node.type == "string":
            start, end = start + 1, end - 1
        for suffix in (b"password", b"passwd", b"secret", b"apikey", b"api_key",
                       b"accesstoken", b"access_token", b"privatekey", b"private_key"):
            if end - start >= len(suffix) and all(
                    (self.source[end - len(suffix) + i] + 32
                     if 65 <= self.source[end - len(suffix) + i] <= 90
                     else self.source[end - len(suffix) + i]) == byte
                    for i, byte in enumerate(suffix)):
                return True
        return False

    def dynamic(self, node):
        if node is None:
            return False
        if node.type in ("string", "number", "true", "false", "null"):
            return False
        if node.type == "template_string":
            return any(c.type == "template_substitution" for c in node.named_children)
        return True

    def flag(self, rule, node):
        key = (node.start_point.row + 1, rule)
        if key in self.matches:
            self.repeated.add(key)
        self.matches[key] = 0

    def field(self, key, value, node, key_node):
        if (SECRET.search(key) or self.credential_name(key_node)) and self.credential_literal(value):
            self.flag("JS-SECRET", node)
        if key.lower() in ("authentication", "authorization", "authrequired") and value and value.type == "false":
            self.flag("JS-AUTH", node)
        if key.lower() in ("csrf", "csrfprotection", "csrf_protection") and value and value.type == "false":
            self.flag("JS-CSRF", node)
        if key.lower() in ("secure", "rejectunauthorized", "httponly") and value and value.type == "false":
            self.flag("JS-CONFIG", node)

    def visit(self, node):
        kind = node.type
        if kind in ("variable_declarator", "assignment_expression", "pair"):
            left = (node.child_by_field_name("name") or node.child_by_field_name("left")
                    or node.child_by_field_name("key"))
            value = node.child_by_field_name("value") or node.child_by_field_name("right")
            name = self.name(left).split(".")[-1] or self.literal(left) or ""
            self.field(name, value, node, left)
            if name in ("innerHTML", "outerHTML") and self.dynamic(value):
                self.flag("JS-XSS", node)
        elif kind == "jsx_attribute":
            children = node.named_children
            if children and self.text(children[0]) == "dangerouslySetInnerHTML":
                self.flag("JS-XSS", node)
        elif kind in ("call_expression", "new_expression"):
            fun = node.child_by_field_name("function") or node.child_by_field_name("constructor")
            name = self.name(fun)
            args_node = node.child_by_field_name("arguments")
            args = args_node.named_children if args_node else []
            first = args[0] if args else None
            method = name.split(".")[-1]
            if method in ("query", "execute", "raw") and first and (
                first.type == "binary_expression" or first.type == "template_string" and self.dynamic(first)
            ):
                self.flag("JS-SQL", node)
            if name in ("crypto.createHash", "createHash") and (self.literal(first) or "").lower() in ("md5", "sha1"):
                self.flag("JS-HASH", node)
            if name in ("jwt.decode", "jsonwebtoken.decode"):
                self.flag("JS-JWT", node)
            if name in ("eval", "global.eval", "Function"):
                self.flag("JS-EXEC", node)
            if name in ("exec", "execSync", "child_process.exec", "child_process.execSync") and self.dynamic(first):
                self.flag("JS-CMD", node)
            if name in ("serialize.unserialize", "unserialize", "nodeSerialize.unserialize"):
                self.flag("JS-DESERIALIZE", node)
            if name in ("fetch", "axios.get", "axios.post", "http.get", "https.get") and self.dynamic(first):
                self.flag("JS-SSRF", node)
            if name in ("fs.readFile", "fs.readFileSync", "fs.createReadStream", "res.sendFile") and self.dynamic(first):
                self.flag("JS-PATH", node)
            if name in ("res.send", "res.write") and self.dynamic(first):
                self.flag("JS-XSS", node)
            if name in ("jwt.verify", "jsonwebtoken.verify") and any(
                c.type == "pair" and self.name(c.child_by_field_name("key")) == "algorithms"
                and c.child_by_field_name("value") and any(self.literal(x) == "none" for x in c.child_by_field_name("value").named_children)
                for arg in args if arg.type == "object" for c in arg.named_children
            ):
                self.flag("JS-JWT", node)
