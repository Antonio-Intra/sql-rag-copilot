"""Stdlib ThreadingHTTPServer exposing the SQL-RAG Copilot API and static web UI."""

from __future__ import annotations

import argparse
import dataclasses
import json
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from sql_rag.config import PROJECT_ROOT, load_config, resolve_project_path
from sql_rag.contracts import ProviderType, RuntimeConfig
from sql_rag.evals.runner import DEFAULT_REPORT_PATH, run_evaluations
from sql_rag.harness import SqlRagHarness
from sql_rag.rag.ontology_retriever import load_ontology


def _serialize(obj: Any) -> Any:
    if isinstance(obj, ProviderType):
        return obj.value
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {k: _serialize(v) for k, v in dataclasses.asdict(obj).items()}
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_serialize(v) for v in obj]
    return obj


class _CopilotAppState:
    def __init__(self, config: RuntimeConfig) -> None:
        self.config = config
        self.harness = SqlRagHarness(config)
        self.web_root = (PROJECT_ROOT / "web").resolve()


def _make_handler(state: _CopilotAppState) -> type[BaseHTTPRequestHandler]:
    class CopilotRequestHandler(BaseHTTPRequestHandler):
        server_version = "SqlRagCopilot/0.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(_serialize(payload), ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length_hdr = self.headers.get("Content-Length", "0")
            try:
                length = int(length_hdr)
            except ValueError:
                length = 0
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}

        def _serve_static(self, req_path: str) -> None:
            decoded = req_path
            for _ in range(2):
                next_decoded = unquote(decoded)
                if next_decoded == decoded:
                    break
                decoded = next_decoded

            rel = decoded.lstrip("/")
            if not rel:
                rel = "index.html"
            if "\x00" in rel or "\\" in rel or ".." in rel.split("/"):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden path."})
                return

            web_root = state.web_root
            if not web_root.is_dir():
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "Static web directory is not available yet."},
                )
                return

            candidate = (web_root / rel).resolve()
            if not candidate.is_relative_to(web_root):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Path traversal blocked."})
                return

            if candidate.is_dir():
                candidate = (candidate / "index.html").resolve()
                if not candidate.is_relative_to(web_root):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Path traversal blocked."})
                    return

            if not candidate.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "File not found."})
                return

            mime_type, _ = mimetypes.guess_type(str(candidate))
            content = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header(
                "Content-Type",
                f"{mime_type or 'application/octet-stream'}; charset=utf-8"
                if (mime_type or "").startswith("text/") or mime_type == "application/javascript"
                else (mime_type or "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                db_file = resolve_project_path(state.config.db_path)
                db_exists = db_file.is_file()
                allowed_tables = sorted(state.harness.retriever.get_allowed_table_names())
                db_rows = 0
                if db_exists:
                    try:
                        import sqlite3

                        with sqlite3.connect(
                            f"file:{db_file.as_posix()}?mode=ro", uri=True
                        ) as conn:
                            for tbl in allowed_tables:
                                db_rows += int(
                                    conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                                )
                    except Exception:
                        db_rows = 0
                configured_providers = ["demo", "ollama"]
                if state.config.gemini_api_key:
                    configured_providers.append("gemini")
                if state.config.openai_api_key:
                    configured_providers.append("openai_compat")
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "provider": state.config.provider.value,
                        "available_providers": [p.value for p in ProviderType],
                        "configured_providers": configured_providers,
                        "db_exists": db_exists,
                        "db_ready": db_exists,
                        "db_rows": db_rows,
                        "allowed_tables": allowed_tables,
                    },
                )
                return

            if path == "/api/ontology":
                ontology = load_ontology(state.config.ontology_path)
                self._send_json(HTTPStatus.OK, ontology)
                return

            if path == "/api/traces":
                qs = parse_qs(parsed.query)
                try:
                    limit = int(qs.get("limit", ["25"])[0])
                except (ValueError, IndexError):
                    limit = 25
                traces = state.harness.tracer.list_traces(limit=limit)
                summary = state.harness.tracer.get_summary()
                self._send_json(HTTPStatus.OK, {"traces": traces, "summary": summary})
                return

            if path == "/api/evals":
                report_file = resolve_project_path(DEFAULT_REPORT_PATH)
                if not report_file.is_file():
                    self._send_json(HTTPStatus.OK, {"status": "not_run", "report": None})
                    return
                report_data = json.loads(report_file.read_text(encoding="utf-8"))
                self._send_json(HTTPStatus.OK, {"status": "ok", "report": report_data})
                return

            self._serve_static(path)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()
            except json.JSONDecodeError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON body: {exc}"})
                return

            if path == "/api/query":
                question = str(body.get("question", "")).strip()
                provider = body.get("provider")
                try:
                    response = state.harness.ask(
                        question=question,
                        provider_override=str(provider) if provider else None,
                    )
                    self._send_json(HTTPStatus.OK, response)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if path == "/api/evals/run":
                provider = body.get("provider")
                try:
                    report = run_evaluations(
                        config=state.config,
                        provider_override=str(provider) if provider else None,
                    )
                    self._send_json(HTTPStatus.OK, {"status": "ok", "report": report})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})

    return CopilotRequestHandler


def create_server(config: RuntimeConfig | None = None) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer instance without starting its loop."""
    cfg = config or load_config()
    state = _CopilotAppState(cfg)
    handler = _make_handler(state)
    return ThreadingHTTPServer((cfg.app_host, cfg.app_port), handler)


def run_server(config: RuntimeConfig | None = None) -> None:
    """Start the HTTP API server blocking until KeyboardInterrupt."""
    cfg = config or load_config()
    server = create_server(cfg)
    print(f"SQL-RAG Copilot listening on http://{cfg.app_host}:{cfg.app_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run SQL-RAG Copilot HTTP API server.")
    parser.add_argument("--host", default=None, help="Bind host override.")
    parser.add_argument("--port", type=int, default=None, help="Bind port override.")
    args = parser.parse_args()

    cfg = load_config()
    if args.host:
        cfg.app_host = args.host
    if args.port:
        cfg.app_port = args.port
    run_server(cfg)


if __name__ == "__main__":
    main()
