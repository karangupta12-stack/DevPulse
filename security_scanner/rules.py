"""Python AST patterns for the isolated worker. No imports from the submitted tree."""
import ast
import re

from .catalog import OPERATIONS


SECRET = re.compile(
    r"(?:^|_)(?:password|passwd|pwd|secret(?:_key)?|api_?key|token|access_key|private_key)$",
    re.I,
)
HTTP = {"requests", "httpx", "urllib.request"}
PROCESS = {"subprocess.run", "subprocess.call", "subprocess.Popen",
           "subprocess.check_call", "subprocess.check_output"}
LOADERS = {"pickle.load", "pickle.loads", "_pickle.load", "_pickle.loads",
           "dill.load", "dill.loads", "yaml.unsafe_load", "yaml.unsafe_load_all"}


def literal(node):
    return node.value if isinstance(node, ast.Constant) else None


def elements(node):
    return node.elts if isinstance(node, (ast.List, ast.Tuple, ast.Set)) else ()


def dictionary(node):
    if isinstance(node, ast.Dict):
        return {literal(k): v for k, v in zip(node.keys, node.values) if isinstance(literal(k), str)}
    return {}


def formatted(node):
    return (
        isinstance(node, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) for v in node.values)
        or isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod))
        or isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"format", "format_map"}
    )


def dynamic(node):
    if node is None or isinstance(node, ast.Constant):
        return False
    if isinstance(node, ast.JoinedStr):
        return formatted(node)
    if isinstance(node, (ast.List, ast.Tuple)):
        return any(dynamic(item) for item in node.elts)
    return True


def credential(name, value):
    return (SECRET.search(name) and isinstance(literal(value), (str, bytes))
            and bool(literal(value).strip()))


class Detector(ast.NodeVisitor):
    def __init__(self):
        self.matches = {}
        self.repeated = set()
        self.aliases = {}
        self.values = {}

    def name(self, node):
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            return self.name(node.value) + "." + node.attr
        return ""

    def resolve(self, node):
        # Follow one local assignment only. Never interpret an expression.
        return self.values.get(node.id, node) if isinstance(node, ast.Name) else node

    def flag(self, rule, node, operation=None):
        if isinstance(node, ast.Call):
            operation = self.name(node.func).split(".")[-1]
        known = OPERATIONS.get(rule, ())
        variant = known.index(operation) + 1 if operation in known else 0
        if (node.lineno, rule) in self.matches:
            self.repeated.add((node.lineno, rule))
        self.matches.setdefault((node.lineno, rule), variant)

    def visit_Compare(self, node):
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
            for field, other in ((node.left, node.comparators[0]), (node.comparators[0], node.left)):
                name = self.name(field).lower().split(".")[-1]
                if name in {"password", "passwd", "pwd"} and (
                    isinstance(field, ast.Attribute) or credential(name, other)
                ):
                    self.flag("PY-PASSWORD", node)
                    if credential(name, other):
                        self.flag("PY-SECRET", node)
        self.generic_visit(node)

    def visit_Import(self, node):
        for item in node.names:
            if item.asname:
                self.aliases[item.asname] = item.name

    def visit_ImportFrom(self, node):
        for item in node.names:
            self.aliases[item.asname or item.name] = f"{node.module}.{item.name}"

    def visit_FunctionDef(self, node):
        outer = self.aliases, self.values
        self.aliases, self.values = self.aliases.copy(), self.values.copy()
        if hasattr(node, "args"):
            args = node.args
            for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
                if arg:
                    self.values.pop(arg.arg, None)
                    self.aliases.pop(arg.arg, None)
        for decorator in node.decorator_list:
            if self.name(decorator).split(".")[-1] == "csrf_exempt":
                self.flag("PY-CSRF", decorator)
        self.generic_visit(node)
        self.aliases, self.values = outer

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def check_field(self, name, value, node):
        if credential(name, value):
            self.flag("PY-SECRET", node)
        if (name == "DEBUG" and literal(value) is True
                or name == "ALLOWED_HOSTS" and any(literal(v) == "*" for v in elements(value))
                or name in {"SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"} and literal(value) is False):
            self.flag("PY-CONFIG", node, name)
        if name in {"permission_classes", "DEFAULT_PERMISSION_CLASSES"}:
            if isinstance(value, (ast.List, ast.Tuple)) and (
                not value.elts or all(
                    str(literal(v) or self.name(v)).split(".")[-1] == "AllowAny" for v in value.elts
                )
            ):
                self.flag("PY-AUTH", node)

    def visit_Assign(self, node):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                self.values[target.id] = node.value
                self.aliases.pop(target.id, None)
                self.check_field(target.id, node.value, node)
            elif isinstance(target, ast.Attribute):
                self.check_field(target.attr, node.value, node)
            elif isinstance(target, ast.Subscript) and isinstance(literal(target.slice), str):
                self.check_field(literal(target.slice), node.value, node)
        self.generic_visit(node)

    visit_AnnAssign = visit_Assign

    def visit_Dict(self, node):
        for key, value in zip(node.keys, node.values):
            if isinstance(literal(key), str):
                self.check_field(literal(key), value, key)
        self.generic_visit(node)

    def visit_Call(self, node):
        name = self.name(node.func)
        module, _, method = name.rpartition(".")
        kw = {k.arg: k.value for k in node.keywords}
        first = self.resolve(node.args[0]) if node.args else None
        for key, value in kw.items():
            if key and credential(key, value):
                self.flag("PY-SECRET", value)
        if method in OPERATIONS["PY-SQL"] and formatted(
            first or self.resolve(kw.get("sql"))
        ):
            self.flag("PY-SQL", node)
        if method == "permission_classes":
            self.check_field(method, first, node)
        if method == "csrf_exempt" or method == "method_decorator" and self.name(first).endswith("csrf_exempt"):
            self.flag("PY-CSRF", node)
        if name in {"hashlib.md5", "hashlib.sha1"} or (
            name == "hashlib.new" and str(literal(first)).lower() in {"md5", "sha1"}
        ):
            if literal(kw.get("usedforsecurity")) is not False:
                self.flag("PY-HASH", node)
        if name in {"jwt.decode", "jwt.encode", "jwt.api_jwt.decode"}:
            options = dictionary(self.resolve(kw.get("options")))
            if (literal(kw.get("verify")) is False
                    or literal(options.get("verify_signature")) is False
                    or str(literal(kw.get("algorithm")) or "").lower() == "none"
                    or any(str(literal(v)).lower() == "none" for v in elements(kw.get("algorithms")))):
                self.flag("PY-JWT", node)
        if name in {"eval", "exec", "builtins.eval", "builtins.exec"}:
            self.flag("PY-EXEC", node)
        if (name in {"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"}
                or name in PROCESS and literal(kw.get("shell")) is True):
            if dynamic(first or self.resolve(kw.get("args"))):
                self.flag("PY-CMD", node)
        if name in LOADERS:
            self.flag("PY-DESERIALIZE", node)
        if name in {"yaml.load", "yaml.load_all"}:
            loader = node.args[1] if len(node.args) > 1 else kw.get("Loader")
            if self.name(loader).split(".")[-1] not in {"SafeLoader", "CSafeLoader"}:
                self.flag("PY-DESERIALIZE", node)
        if method in OPERATIONS["PY-XSS"] and dynamic(
            first or self.resolve(kw.get("content"))
        ):
            escaped = isinstance(first, ast.Call) and self.name(first.func).split(".")[-1] in {
                "escape", "conditional_escape", "format_html", "format_html_join"
            }
            plain = method == "HttpResponse" and literal(kw.get("content_type")) == "text/plain"
            if not (plain or escaped):
                self.flag("PY-XSS", node)
        if module in HTTP and method in OPERATIONS["PY-SSRF"]:
            index = 1 if method == "request" and module != "urllib.request" else 0
            url = self.resolve(node.args[index] if len(node.args) > index else kw.get("url"))
            fixed_origin = (isinstance(url, ast.JoinedStr) and url.values
                            and re.match(r"^https?://[a-zA-Z0-9.-]+(?::[0-9]+)?/",
                                         str(literal(url.values[0]))))
            if dynamic(url) and not fixed_origin:
                self.flag("PY-SSRF", node)
        if name in {"open", "builtins.open", "io.open", "os.open", "send_file", "flask.send_file"}:
            if dynamic(first or self.resolve(kw.get("file"))):
                self.flag("PY-PATH", node)
        self.generic_visit(node)
