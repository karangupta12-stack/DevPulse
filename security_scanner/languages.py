"""Language identifiers, versioned rulesets and trusted rule registries."""
from .catalog import RULES
from .javascript_catalog import JS_RULES
from .java_catalog import JAVA_RULES

EXTENSIONS = {".py": "python", ".js": "javascript", ".jsx": "jsx",
              ".ts": "typescript", ".tsx": "tsx", ".java": "java"}
RULESETS = {"python": "python-v1", "javascript": "javascript-v1",
            "jsx": "jsx-v1", "typescript": "typescript-v1", "tsx": "tsx-v1", "java": "java-v1"}
LABELS = {"python": "Python", "javascript": "JavaScript", "jsx": "JSX",
          "typescript": "TypeScript", "tsx": "TSX", "java": "Java"}


def rules_for(language):
    if language == "python":
        return RULES
    if language == "java":
        return JAVA_RULES
    if language in RULESETS:
        return JS_RULES
    return {}
