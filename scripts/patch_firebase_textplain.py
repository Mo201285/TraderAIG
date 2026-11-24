"""Container-startup compatibility patch for POST /auth/firebase.

Makes the Firebase token exchange accept a JSON body under ANY
Content-Type (including text/plain), so a browser can send it as a CORS
simple request and skip the preflight. This is a compatibility shim for
the Cloady edge, whose ~10s per-request latency makes the preflight +
POST pair unreliable from browsers.

Idempotent: if the endpoint is already patched, exits without changes.
Never fails startup: always exits 0.
"""
import sys

TARGET = "operations/api.py"
OLD_SIG = "def firebase_session(payload: Dict, request: Request) -> Dict:"
NEW_SIG = "async def firebase_session(request: Request) -> Dict:"
OLD_TOKEN = '    token = payload.get("id_token")'


def main():
    try:
        raw = open(TARGET, "rb").read()
    except OSError:
        return 0
    newline = "\r\n" if b"\r\n" in raw else "\n"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return 0
    if NEW_SIG in text:
        return 0
    if OLD_SIG not in text or OLD_TOKEN not in text:
        return 0
    nl = newline
    new_token = (
        "    # Accept a JSON body under any Content-Type (incl. text/plain)" + nl +
        "    # so a browser can send this as a CORS simple request (no preflight)." + nl +
        "    try:" + nl +
        "        _raw = await request.body()" + nl +
        "        _payload = json.loads(_raw.decode(\"utf-8\")) if _raw else {}" + nl +
        "    except Exception:" + nl +
        "        _payload = {}" + nl +
        "    if not isinstance(_payload, dict):" + nl +
        "        raise HTTPException(status_code=422, detail=\"Input should be a valid dictionary\")" + nl +
        "    token = _payload.get(\"id_token\")"
    )
    text = text.replace(OLD_SIG, NEW_SIG, 1)
    text = text.replace(OLD_TOKEN, new_token, 1)
    data = text.encode("utf-8")
    if raw.startswith(b"\xef\xbb\xbf"):
        data = b"\xef\xbb\xbf" + data
    open(TARGET, "wb").write(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
