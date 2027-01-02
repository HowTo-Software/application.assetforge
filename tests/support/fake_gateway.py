"""A stand-in for the HTS AI Gateway for local end-to-end tests: the OpenAI protocol plus the Memória IA connector, with fixed answers.

    python tests/support/fake_gateway.py --port 8131 --key sk-e2e-gateway-key
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOUSE = {"floors": 2, "roof_type": "hip", "roof_color": "dark_gray", "wall_material": "brick", "wall_color": "brick_red", "lower_wall_material": "none",
         "lower_wall_color": "none", "trim_color": "cream", "door_color": "orange", "door_position": "right", "windows_front_per_floor": [1, 2],
         "porch": "portico", "garage": False, "garage_side": "none", "chimney": False, "volumes": "single", "bay_window": True}
THING = {"subject": "red box", "subject_pt": "caixa vermelha", "kind": "prop", "description": "A plain red box.", "colors": ["red"], "materials": ["painted metal"],
         "parts": ["lid"], "isolated_object": True, "confidence": 0.9}


CUT = {"subject": "thing", "camera_around": 0, "camera_above": 0, "code": 'cut("all", 0.3, 0.05, material=mat("m", "#aa3311"))'}


def answer(body: dict) -> str:
    text = json.dumps(body["messages"])
    if "CURRENT SCRIPT:" in text:
        return json.dumps({**CUT, "score": 8.5, "issues": ["none"]})
    if "Write a Blender script" in text:
        return json.dumps(CUT)
    if "one word" in text.lower() or "single word" in text.lower():
        return "red" if "image_url" in text else "ready"
    if '\\"subject_pt\\"' in text:
        return json.dumps(THING)
    if "image_url" in text:
        return json.dumps({"category": "house", "subject": "brick house", "isolated_object": True, "house": HOUSE})
    return json.dumps({"category": "hospital", "floors": 5, "style": "modern"})


class FakeGateway(BaseHTTPRequestHandler):
    key = ""

    def _json(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("x-litellm-call-id", "fake-call")
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self) -> bool:
        if self.headers.get("Authorization") == f"Bearer {self.key}":
            return True
        self._json(401, {"error": {"message": "Invalid key"}})
        return False

    def do_GET(self) -> None:  # noqa: N802
        if not self._allowed():
            return
        if self.path == "/v1/models":
            self._json(200, {"data": [{"id": "assetforge-vision"}, {"id": "assetforge"}, {"id": "smart"}]})
        elif self.path == "/v1/model/info":
            self._json(200, {"data": [{"model_name": "assetforge-vision", "model_info": {"mode": "chat", "supports_vision": True}},
                                      {"model_name": "assetforge", "model_info": {"mode": "chat", "supports_vision": False}}]})
        else:
            self._json(404, {})

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self._allowed():
            return
        if self.path == "/v1/chat/completions":
            self._json(200, {"model": f"fake-{body['model']}", "choices": [{"message": {"content": answer(body)}, "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}})
        elif self.path == "/connectors/memoria/v1/context":
            self._json(200, {"items": [{"summary": "Reviewers preferred lower roofs.", "level": "candidate"}]})
        elif self.path == "/connectors/memoria/v1/events":
            self._json(200, {"results": [{"result": "accepted"} for _ in body["events"]]})
        else:
            self._json(404, {})

    def log_message(self, *args: object) -> None:
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--key", required=True)
    options = parser.parse_args()
    FakeGateway.key = options.key
    ThreadingHTTPServer(("127.0.0.1", options.port), FakeGateway).serve_forever()
