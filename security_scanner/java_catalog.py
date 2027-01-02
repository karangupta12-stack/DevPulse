"""Only these fixed strings can become Java findings."""
from .catalog import Rule


JAVA_RULES = {
    "JAVA-SQL": Rule(
        "SQL injection", "HIGH", "MEDIUM", "CWE-89", "A03:2021",
        "[JDBC].query([constructed SQL])",
        "Building SQL with input can change the statement before JDBC binds parameters.",
        "Use PreparedStatement placeholders or JdbcTemplate bind arguments. Allowlist identifiers."),
    "JAVA-AUTH": Rule(
        "Insecure authentication and authorization", "HIGH", "MEDIUM", "CWE-862", "A01:2021",
        "[access policy].permitAll()",
        "A permissive policy may expose operations intended for authenticated users.",
        "Restrict public routes explicitly and require authenticated access or specific authorities elsewhere."),
    "JAVA-SECRET": Rule(
        "Hardcoded secrets", "HIGH", "MEDIUM", "CWE-798", "A07:2021",
        "[credential] = [redacted]",
        "Literal credentials can leak through repositories and packaged class files.",
        "Rotate exposed credentials and inject replacements from a secret manager at runtime."),
    "JAVA-HASH": Rule(
        "Weak cryptography", "MEDIUM", "HIGH", "CWE-328", "A02:2021",
        "MessageDigest.getInstance([weak digest])",
        "The digest may use MD5 or SHA-1, or its literal could not be interpreted safely. Review the original code.",
        "Verify the algorithm. Use SHA-256 or stronger for integrity and an adaptive password encoder for passwords."),
    "JAVA-CSRF": Rule(
        "CSRF", "MEDIUM", "HIGH", "CWE-352", "A01:2021",
        "[security].csrf().disable()",
        "Disabling Spring Security CSRF checks can expose browser sessions to forged requests.",
        "Keep CSRF protection enabled for cookie-authenticated routes and submit the CSRF token."),
    "JAVA-JWT": Rule(
        "JWT security", "HIGH", "MEDIUM", "CWE-347", "A02:2021",
        "[JWT].decode([redacted])",
        "Decoding a token alone does not establish that its claims are authentic.",
        "Use a configured JWT verifier with a trusted signing algorithm, key, issuer, audience and expiry checks."),
    "JAVA-CONFIG": Rule(
        "Insecure configuration", "HIGH", "HIGH", "CWE-297", "A07:2021",
        "[TLS].setHostnameVerifier([accept all])",
        "An unconditional hostname check can accept certificates for the wrong server.",
        "Use the default HTTPS hostname verifier and a trusted certificate store."),
    "JAVA-EXEC": Rule(
        "Unsafe code execution", "HIGH", "MEDIUM", "CWE-95", "A03:2021",
        "[script engine].eval([dynamic script])",
        "A dynamic script may execute with the application's privileges.",
        "Replace dynamic evaluation with a fixed set of operations and validated parameters."),
    "JAVA-CMD": Rule(
        "Command injection", "HIGH", "MEDIUM", "CWE-78", "A03:2021",
        "[process].start([dynamic command])",
        "Untrusted input may select executables, control arguments or reach a shell.",
        "Use a fixed ProcessBuilder executable and validated separate arguments. Avoid a shell."),
    "JAVA-DESERIALIZE": Rule(
        "Unsafe deserialization", "HIGH", "MEDIUM", "CWE-502", "A08:2021",
        "[object stream].readObject()",
        "Deserializing an untrusted Java object graph can trigger unexpected class behavior.",
        "Use a schema-bound data format. If native serialization is required, restrict classes and graph size with ObjectInputFilter."),
    "JAVA-XSS": Rule(
        "XSS", "HIGH", "MEDIUM", "CWE-79", "A03:2021",
        "[response].getWriter().write([dynamic content])",
        "Unescaped servlet output in HTML can inject scripts into the response.",
        "Use an autoescaping template or context-specific output encoding and set the intended content type."),
    "JAVA-SSRF": Rule(
        "SSRF", "HIGH", "MEDIUM", "CWE-918", "A10:2021",
        "[HTTP client].request([dynamic destination])",
        "A caller-controlled destination can expose internal network services.",
        "Allowlist HTTPS origins, validate redirects and restrict outbound access to internal addresses."),
    "JAVA-PATH": Rule(
        "Path traversal", "HIGH", "MEDIUM", "CWE-22", "A01:2021",
        "[filesystem].open([dynamic path])",
        "A dynamic path can escape the intended directory.",
        "Map identifiers to trusted files or resolve real paths and enforce containment including symbolic links."),
}
