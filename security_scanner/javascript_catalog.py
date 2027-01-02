"""Trusted display strings for JavaScript-family findings."""
from .catalog import Rule

JS_RULES = {
    "JS-SQL": Rule("SQL injection", "HIGH", "MEDIUM", "CWE-89", "A03:2021", "[database].query([dynamic SQL])", "Constructed SQL can let data alter a query.", "Use parameterized queries and allowlist dynamic identifiers."),
    "JS-AUTH": Rule("Insecure authentication and authorization", "HIGH", "MEDIUM", "CWE-862", "A01:2021", "[authentication] = false", "Disabling authentication can expose protected operations.", "Require authentication and enforce authorization on each resource."),
    "JS-SECRET": Rule("Hardcoded secrets", "HIGH", "MEDIUM", "CWE-798", "A07:2021", "[credential] = [redacted]", "A literal credential can be disclosed with the source.", "Rotate exposed credentials and load replacements from a secret manager."),
    "JS-HASH": Rule("Weak cryptography", "MEDIUM", "MEDIUM", "CWE-328", "A02:2021", "crypto.createHash([weak algorithm])", "MD5 or SHA-1 can be unsafe for security-sensitive hashing.", "Use a modern digest or an appropriate password hashing function."),
    "JS-CSRF": Rule("CSRF", "MEDIUM", "MEDIUM", "CWE-352", "A01:2021", "[csrf protection] = false", "Disabling CSRF protection can expose cookie-authenticated operations.", "Validate CSRF tokens for unsafe cookie-authenticated requests."),
    "JS-JWT": Rule("JWT security", "HIGH", "HIGH", "CWE-347", "A02:2021", "jwt.[operation]([unsafe settings])", "Unverified JWT claims may be forged.", "Verify signatures with an explicit trusted algorithm, issuer and audience."),
    "JS-CONFIG": Rule("Insecure configuration", "MEDIUM", "MEDIUM", "CWE-16", "A05:2021", "[security setting] = false", "A disabled transport or cookie security setting may expose sensitive operations.", "Enable TLS verification and secure cookie settings in production."),
    "JS-EXEC": Rule("Unsafe code execution", "HIGH", "HIGH", "CWE-95", "A03:2021", "[dynamic code execution]([redacted])", "Evaluating strings as code can execute attacker-controlled instructions.", "Use a data parser and schema validation instead of evaluating code."),
    "JS-CMD": Rule("Command injection", "HIGH", "MEDIUM", "CWE-78", "A03:2021", "[shell command]([dynamic input])", "A shell can interpret metacharacters in a dynamic command.", "Use a fixed executable with validated arguments and avoid shell execution."),
    "JS-DESERIALIZE": Rule("Unsafe deserialization", "HIGH", "MEDIUM", "CWE-502", "A08:2021", "[unsafe deserialization]([redacted])", "Object deserialization may execute code or construct dangerous objects.", "Use JSON.parse and validate the resulting data."),
    "JS-XSS": Rule("XSS", "HIGH", "MEDIUM", "CWE-79", "A03:2021", "[unescaped HTML] = [dynamic content]", "Injecting unescaped HTML may execute attacker-controlled scripts.", "Use framework escaping and sanitize HTML with a maintained allowlist sanitizer."),
    "JS-SSRF": Rule("SSRF", "HIGH", "MEDIUM", "CWE-918", "A10:2021", "[HTTP client]([dynamic URL])", "A dynamic destination may reach internal network services.", "Allowlist destinations and restrict outbound network access."),
    "JS-PATH": Rule("Path traversal", "HIGH", "MEDIUM", "CWE-22", "A01:2021", "[filesystem access]([dynamic path])", "A dynamic path may access files outside the intended directory.", "Map allowed identifiers to paths and enforce containment under a trusted directory."),
}
