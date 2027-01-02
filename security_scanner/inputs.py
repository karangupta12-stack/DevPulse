"""Strict, memory-only handling. No request fields become report metadata."""
import json
import re
import uuid
from io import BytesIO
from pathlib import PurePath

from django.core.exceptions import SuspiciousOperation
from django.core.files.uploadhandler import MemoryFileUploadHandler
from django.http.multipartparser import MultiPartParser, MultiPartParserError
from django.http.request import UnreadablePostError
from django.utils.http import parse_header_parameters
from django.views.decorators.debug import sensitive_variables

from .analyzer import InvalidSource
from .limits import MAX_BODY, MAX_BYTES
from .languages import EXTENSIONS, RULESETS


class TooLarge(Exception):
    pass


class UnsupportedSource(Exception):
    pass


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise InvalidSource
    return obj


@sensitive_variables()
def uploaded_source(content_type, body, with_language=False, declared_language=None):
    _, parameters = parse_header_parameters(content_type)
    boundary = parameters.get("boundary", "").encode("ascii")
    delimiter = b"--" + boundary
    if (not boundary or not body.startswith(delimiter + b"\r\n")
            or not body.rstrip(b"\r\n").endswith(b"\r\n" + delimiter + b"--")
            or len(re.findall(rb"(?m)^" + re.escape(delimiter) + rb"(?:--)?\r?$", body)) != 2):
        raise InvalidSource
    header_end = body.find(b"\r\n\r\n", len(delimiter) + 2)
    if header_end < 0 or header_end > 16384:
        raise InvalidSource
    headers = body[len(delimiter) + 2:header_end].split(b"\r\n")
    names = []
    for header in headers:
        name, sep, value = header.partition(b":")
        if not sep or not re.fullmatch(rb"[A-Za-z0-9-]+", name) or not value.strip():
            raise InvalidSource
        names.append(name.lower())
    if (len(names) != len(set(names)) or b"content-disposition" not in names
            or b"content-transfer-encoding" in names):
        raise InvalidSource
    # Django's multipart parser treats boundary-like strings within a part as
    # delimiters. Substitute a fresh boundary at the two verified delimiter lines.
    replacement = ("scan-" + uuid.uuid4().hex).encode("ascii")
    while replacement in body:
        replacement = ("scan-" + uuid.uuid4().hex).encode("ascii")
    end = body.rfind(b"\r\n" + delimiter + b"--")
    body = (b"--" + replacement + body[len(delimiter):end]
            + b"\r\n--" + replacement + body[end + 2 + len(delimiter):])
    content_type = "multipart/form-data; boundary=" + replacement.decode("ascii")
    parser = MultiPartParser(
        {"CONTENT_TYPE": content_type, "CONTENT_LENGTH": len(body)},
        BytesIO(body), [MemoryFileUploadHandler()], encoding="utf-8",
    )
    fields, files = parser.parse()
    if fields or set(files) != {"file"} or len(files.getlist("file")) != 1:
        raise InvalidSource
    with files["file"] as upload:
        language = EXTENSIONS.get(PurePath(upload.name).suffix)
        if language is None or (declared_language is not None and declared_language != language):
            raise UnsupportedSource
        source = upload.read(MAX_BYTES + 1)
        return (source, language) if with_language else source


@sensitive_variables()
def read_source(request, with_language=False):
    try:
        if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_BODY:
            raise TooLarge
        body = request.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise TooLarge
        media_type = request.content_type.split(";", 1)[0].lower().strip()
        if media_type == "application/json":
            data = json.loads(body.decode("utf-8"), object_pairs_hook=unique_object)
            if (not isinstance(data, dict) or set(data) - {"code", "language"}
                    or not isinstance(data.get("code"), str)):
                raise InvalidSource
            language = data.get("language", "python")
            if not isinstance(language, str) or language not in RULESETS:
                raise UnsupportedSource
            source = data["code"].encode("utf-8")
        elif media_type == "multipart/form-data":
            source, language = uploaded_source(request.content_type, body, with_language=True,
                                               declared_language=request.headers.get("X-Scan-Language"))
        else:
            raise UnsupportedSource
        if len(source) > MAX_BYTES:
            raise TooLarge
        text = source.decode("utf-8-sig")
        if not text.strip() or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", text):
            raise InvalidSource
        return (source, language) if with_language else source
    except (ValueError, LookupError, RecursionError, OverflowError, MultiPartParserError,
            SuspiciousOperation, UnreadablePostError):
        raise InvalidSource from None
