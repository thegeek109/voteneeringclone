"""A fake eBulkSMS for the end-to-end walk (127.0.0.1 only; never the real one).

Answers the three calls the API makes, the way eBulkSMS does:
  POST /sendsms.json                 {"response": {"status", "totalsent", "cost"}}
  GET  /getdlr.json?username&apikey  each delivery report once, then never again
  GET  /balance/{username}/{apikey}  the units left, as plain text

A number ending 8199 answers INVALID_RECIPIENT; anything else SUCCESS (1 unit).
Each message is written to <work>/sms-outbox.jsonl (msgid, the number's last
4 digits, the text) so the walk can sign in with a PIN sent by SMS, as an agent
would read it off their phone. Local scratch only, like accounts.json.

Run: python fake_ebulksms.py <work dir> <port> <username> <api key>
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

WORK, PORT, USERNAME, API_KEY = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]
OUTBOX = WORK / "sms-outbox.jsonl"
lock = threading.Lock()
reports: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:  # the URLs hold the key: log nothing
        pass

    def reply(self, code: int, body: str, kind: str = "application/json") -> None:
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/sendsms.json":
            return self.reply(404, "{}")
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.reply(200, json.dumps({"response": {"status": "UNKNOWN_CONTENTTYPE"}}))
        try:
            sms = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))["SMS"]
            auth, msg = sms["auth"], sms["message"]
            [to] = sms["recipients"]["gsm"]
        except Exception:  # noqa: BLE001
            return self.reply(200, json.dumps({"response": {"status": "INVALID_JSON"}}))
        if auth.get("username") != USERNAME or auth.get("apikey") != API_KEY:
            status = "AUTH_FAILURE"
        elif msg.get("sender") != "Kefiano":
            status = "INVALID_SENDER"
        elif str(to.get("msidn", "")).endswith("8199"):
            status = "INVALID_RECIPIENT"
        else:
            status = "SUCCESS"
        ok = status == "SUCCESS"
        with lock:
            with OUTBOX.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"msgid": to.get("msgid"), "last4": str(to.get("msidn", ""))[-4:],
                                    "status": status, "text": msg.get("messagetext"),
                                    "dnd": sms.get("dndsender"), "flash": msg.get("flash")}) + "\n")
            if ok:
                reports.append({"uniqueid": to.get("msgid"), "status": "DELIVRD",
                                "mobilenumber": to.get("msidn")})
        self.reply(200, json.dumps({"response": {"status": status, "totalsent": 1 if ok else 0,
                                                  "cost": 1 if ok else 0}}))

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/getdlr.json":
            q = parse_qs(url.query)
            if q.get("username") != [USERNAME] or q.get("apikey") != [API_KEY]:
                return self.reply(200, json.dumps({"response": {"status": "AUTH_FAILURE"}}))
            with lock:
                out = list(reports)
                reports.clear()
            return self.reply(200, json.dumps({"dlr": out}))
        parts = url.path.split("/")
        if len(parts) == 4 and parts[1] == "balance":
            if unquote(parts[2]) != USERNAME or unquote(parts[3]) != API_KEY:
                return self.reply(200, "AUTH_FAILURE", "text/plain")
            return self.reply(200, "1234.50", "text/plain")
        self.reply(404, "{}")


if __name__ == "__main__":
    OUTBOX.write_text("", encoding="utf-8")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
