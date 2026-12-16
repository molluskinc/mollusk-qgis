"""A local stand-in for the API, run as a separate process by the QGIS tests (so QGIS's own network stack,
QgsBlockingNetworkRequest, is what talks to it). Every request is logged as one JSON line.

Usage: python fake_server.py PORT LOGFILE [RECORDS_REMAINING]
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

from tests.fakes import FakeApi, json_response  # noqa: E402

PORT = int(sys.argv[1])
LOG = sys.argv[2]
REMAINING = int(sys.argv[3]) if len(sys.argv) > 3 else 199000
state = {"429_sent": False}


def handler(method, path, payload):
    if path == "/v1/usage":
        return json_response(
            200,
            {
                "plan": "free",
                "records_used": 0,
                "records_limit": 200000,
                "records_remaining": REMAINING,
                "resets": "2027-01-01T00:00:00Z",
            },
        )
    if path == "/v1/geocode/bulk":
        items = payload["addresses"]
        if any("RATE429" in (it.get("address") or "") for it in items) and not state["429_sent"]:
            state["429_sent"] = True
            return json_response(
                429,
                {"error": {"code": "rate_limited", "message": "slow down", "request_id": "x"}},
                {"Retry-After": "1", "X-RateLimit-Limit": "10"},
            )
        if any("NOMATCH" in (it.get("address") or it.get("street") or "") for it in items):
            res = []
            for i, it in enumerate(items):
                text = it.get("address") or it.get("street") or ""
                if "NOMATCH" in text:
                    res.append(
                        {
                            "index": i,
                            "id": it["id"],
                            "code": "NO_MATCH",
                            "confidence": 0,
                            "notes": ["unknown_street"],
                            "address": {"formatted": text},
                        }
                    )
                else:
                    one = json.loads(api.default("POST", path, {"addresses": [it]}).body)["results"][0]
                    res.append(dict(one, index=i))
            return json_response(
                200,
                {
                    "request_id": "r",
                    "results": res,
                    "data_version": "d",
                    "code_version": "c",
                    "attribution": ["Public parcel, building footprint and address data"],
                },
                api.headers(),
            )
    if path == "/v1/geocode" and payload and payload.get("address") == "AMBIG":
        return json_response(
            200,
            {
                "request_id": "r",
                "data_version": "d",
                "code_version": "c",
                "attribution": ["a"],
                "result": {
                    "code": "AMBIGUOUS",
                    "confidence": 0,
                    "candidates": [
                        {
                            "candidate_id": "c1.ZZ.99001.main_20st.10.00001",
                            "county_fips": "99001",
                            "accuracy": "parcel",
                            "address": {"formatted": "10 Main St, Springfield"},
                        },
                        {
                            "candidate_id": "c1.ZZ.99003.main_20st.10.00003",
                            "county_fips": "99003",
                            "accuracy": "parcel",
                            "address": {"formatted": "10 Main St, Fairview"},
                        },
                    ],
                },
            },
            api.headers(),
        )
    return None


api = FakeApi(rate=10, handler=handler)


class H(BaseHTTPRequestHandler):
    def _do(self, method):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else None
        headers = {k: v for k, v in self.headers.items()}
        r = api(method, "http://local" + self.path, headers, body)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "method": method,
                        "path": self.path,
                        "status": r.status,
                        "auth": headers.get("Authorization"),
                        "ua": headers.get("User-Agent"),
                        "client": headers.get("X-Mollusk-Client"),
                        "payload": json.loads(body) if body else None,
                    }
                )
                + "\n"
            )
        self.send_response(r.status)
        for k, v in r.headers.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(r.body)))
        self.end_headers()
        self.wfile.write(r.body)

    def do_GET(self):  # noqa: N802
        self._do("GET")

    def do_POST(self):  # noqa: N802
        self._do("POST")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print("ready", flush=True)
    srv.serve_forever()
