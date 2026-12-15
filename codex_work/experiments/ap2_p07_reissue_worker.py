"""Persistent local trusted-surface issuer for the P07 replay."""

from contextlib import redirect_stdout
import json
from pathlib import Path
from queue import Queue
import runpy
import subprocess
import sys
from threading import Thread
from time import perf_counter_ns
from unittest.mock import patch

from jwcrypto import jwk, jws

from experiments.ap2_p07_response_replay import instrument


class ReissueWorker:
    def __init__(self, script, env, log_path):
        self.response = Queue()
        self.started = perf_counter_ns()
        command = [sys.executable, "-X", "utf8", "-B", "-m", "experiments.ap2_p07_reissue_worker", str(script)]
        with log_path.open("w", encoding="utf-8") as log:
            self.process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=log, text=True, encoding="utf-8")
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            ready = self._receive()
            if ready.get("status") != "ready":
                raise RuntimeError("Trusted-surface issuer failed to initialize")
            self.ready = perf_counter_ns()
        except BaseException:
            self.close()
            raise

    def _read(self):
        for line in self.process.stdout:
            self.response.put(line)
        self.response.put(None)

    def _receive(self):
        line = self.response.get(timeout=30)
        if line is None:
            raise RuntimeError("Trusted-surface issuer closed its output")
        result = json.loads(line)
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def issue(self, request):
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        return self._receive()

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
        self.reader.join(timeout=3)
        self.process.stdout.close()


def serve(script):
    with redirect_stdout(sys.stderr):
        tool = runpy.run_path(str(script))["MT"]
        tool._get_agent_provider_signing_key()
        # Initialize the cryptography backend outside the measure. This key is
        # unrelated to mandates, never leaves this process, and is discarded.
        key = jwk.JWK.generate(kty="EC", crv="P-256")
        probe = jws.JWS(b"P07 local worker readiness")
        probe.add_signature(key, alg="ES256", protected={"alg": "ES256"})
        probe.verify(key)
        del key, probe
    print(json.dumps({"status": "ready"}), flush=True)
    for line in sys.stdin:
        operations = []
        phases = {"child_issue_start": perf_counter_ns()}
        try:
            with redirect_stdout(sys.stderr):
                with patch.object(jws.JWS, "add_signature", instrument(jws.JWS.add_signature, operations, "sign")):
                    with patch.object(jws.JWS, "verify", instrument(jws.JWS.verify, operations, "verify")):
                        result = tool.assemble_and_sign_mandates(json.loads(line))
            phases["child_issue_return"] = perf_counter_ns()
            ids = {key: result[key] for key in ("open_checkout_hash", "open_checkout_mandate", "open_payment_mandate")}
            response = {"ids": ids, "phases": phases, "operations": operations}
        except Exception as error:
            response = {"error": f"{type(error).__name__}: {str(error)[:250]}"}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
