"""Trusted display text. Source text is never used as display text."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    category: str
    severity: str
    confidence: str
    cwe: str
    owasp: str
    snippet: str
    explanation: str
    fix: str


RULES = {
    "PY-SQL": Rule(
        "SQL injection", "HIGH", "MEDIUM", "CWE-89", "A03:2021",
        "[database].[query]([formatted SQL])",
        "Formatting values into SQL can allow input to change query structure.",
        "Use bound parameters for values and allowlist any dynamic identifiers.",
    ),
    "PY-AUTH": Rule(
        "Insecure authentication and authorization", "HIGH", "MEDIUM", "CWE-862", "A01:2021",
        "permission_classes = [public access]",
        "A public permission policy may expose operations intended for members.",
        "Confirm the endpoint is public or require authentication and object-level permission checks.",
    ),
    "PY-PASSWORD": Rule(
        "Insecure authentication and authorization", "HIGH", "MEDIUM", "CWE-256", "A07:2021",
        "[password] == [redacted]",
        "Direct password comparison may indicate a plaintext credential check.",
        "Use Django authenticate or check_password with a stored password hash.",
    ),
    "PY-SECRET": Rule(
        "Hardcoded secrets", "HIGH", "MEDIUM", "CWE-798", "A07:2021",
        "[credential] = [redacted]",
        "A credential-like field has a literal value that could be disclosed with the source.",
        "Rotate exposed credentials and load replacements from a secret manager.",
    ),
    "PY-HASH": Rule(
        "Weak cryptography", "MEDIUM", "MEDIUM", "CWE-328", "A02:2021",
        "hashlib.[weak digest]([redacted])",
        "MD5 or SHA-1 may be unsuitable for security-sensitive hashing.",
        "Use SHA-256 or stronger for integrity and Django password hashers for passwords.",
    ),
    "PY-CSRF": Rule(
        "CSRF", "MEDIUM", "HIGH", "CWE-352", "A01:2021",
        "csrf_exempt([view])",
        "Disabling CSRF checks may allow forged cookie-authenticated requests.",
        "Keep CSRF middleware enabled and validate CSRF tokens on unsafe requests.",
    ),
    "PY-JWT": Rule(
        "JWT security", "HIGH", "HIGH", "CWE-347", "A02:2021",
        "jwt.[operation]([unsafe verification settings])",
        "Unsigned or unverified JWTs may allow fabricated identity claims.",
        "Require a trusted key and an explicit signed algorithm. Verify expiration, issuer and audience.",
    ),
    "PY-CONFIG": Rule(
        "Insecure configuration", "MEDIUM", "MEDIUM", "CWE-16", "A05:2021",
        "[configuration] = [insecure value]",
        "Debug mode, wildcard hosts or insecure cookies may expose the application.",
        "Disable production debugging, restrict allowed hosts and require secure cookies over HTTPS.",
    ),
    "PY-EXEC": Rule(
        "Unsafe code execution", "HIGH", "HIGH", "CWE-95", "A03:2021",
        "[dynamic code execution]([redacted])",
        "Evaluating code strings can run arbitrary instructions with application privileges.",
        "Use a data parser such as JSON with schema validation or dispatch allowlisted operations.",
    ),
    "PY-CMD": Rule(
        "Command injection", "HIGH", "MEDIUM", "CWE-78", "A03:2021",
        "[shell]([dynamic command])",
        "A shell can interpret metacharacters in dynamically constructed commands.",
        "Use a fixed executable, validated argument list and shell=False.",
    ),
    "PY-DESERIALIZE": Rule(
        "Unsafe deserialization", "HIGH", "MEDIUM", "CWE-502", "A08:2021",
        "[unsafe loader]([redacted])",
        "An unsafe object loader can construct executable objects from untrusted data.",
        "Use JSON or yaml.safe_load and validate the resulting data structure.",
    ),
    "PY-XSS": Rule(
        "XSS", "HIGH", "MEDIUM", "CWE-79", "A03:2021",
        "[unescaped HTML]([dynamic content])",
        "Rendering dynamic content without escaping may inject browser scripts.",
        "Use autoescaped templates or format_html with a fixed template and escaped arguments.",
    ),
    "PY-SSRF": Rule(
        "SSRF", "HIGH", "MEDIUM", "CWE-918", "A10:2021",
        "[HTTP client]([dynamic URL])",
        "A caller-controlled destination may reach internal services.",
        "Allowlist schemes and hosts, restrict outbound networks and revalidate redirects.",
    ),
    "PY-PATH": Rule(
        "Path traversal", "HIGH", "MEDIUM", "CWE-22", "A01:2021",
        "[filesystem access]([dynamic path])",
        "A dynamic path may allow access outside the intended directory.",
        "Map allowed identifiers to files or enforce containment under a trusted directory after resolution.",
    ),
}


# Retain only recognized operation names. Indices, never text from the AST,
# identify the snippet variant in the worker protocol.
OPERATIONS = {
    "PY-SQL": ("execute", "executemany", "raw", "RawSQL", "extra"),
    "PY-EXEC": ("eval", "exec"),
    "PY-CMD": ("system", "popen", "getoutput", "getstatusoutput", "run", "call",
               "Popen", "check_call", "check_output"),
    "PY-DESERIALIZE": ("load", "loads", "load_all", "unsafe_load", "unsafe_load_all"),
    "PY-XSS": ("mark_safe", "Markup", "HttpResponse", "render_template_string"),
    "PY-SSRF": ("get", "post", "put", "patch", "delete", "head", "urlopen", "request"),
    "PY-PATH": ("open", "send_file"),
    "PY-HASH": ("md5", "sha1", "new"),
    "PY-JWT": ("encode", "decode"),
    "PY-CONFIG": ("DEBUG", "ALLOWED_HOSTS", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"),
}


def redacted_snippet(rule, variant):
    if type(variant) is not int or not 0 <= variant <= len(OPERATIONS.get(rule, ())):
        raise ValueError
    if not variant:
        return RULES[rule].snippet
    operation = OPERATIONS[rule][variant - 1]
    if rule == "PY-CONFIG":
        return f"{operation} = [redacted]"
    if rule == "PY-CMD" and operation in {"Popen", "call", "run", "check_call", "check_output"}:
        return f"{operation}([redacted], shell=True)"
    return f"{operation}([redacted])"
