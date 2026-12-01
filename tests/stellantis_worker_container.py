#!/usr/bin/env python3
"""Build the Stellantis OAuth worker image and prove it does its job.

The worker is the one image this package BUILDS rather than pulls, so a broken
Dockerfile, a pin with no wheel for the base image's Python, or an upstream
API removed by a dependency bump only shows up here. Each step below fails the
run:

  1. `docker build` of stack/stellantis-worker succeeds;
  2. /health answers 200 with the browser launched at startup -- not
     relaunched by the health handler, which would hide a dead startup hook;
  3. POST / without credentials answers 400 "Missing required params";
  4. POST / against a stand-in login (tests/stellantis_worker/fixture_server.py)
     answers 200 with the code carried by the final mymap:// redirect: the
     page selectors, the typing, the clicks and the requestfailed capture all
     work with the pinned Playwright.

The container is a THROWAWAY one with NO network (`--network none`); every
request runs inside it with `docker exec`. Nothing is published on the host,
so the production worker's 127.0.0.1:3000 is never touched.

Needs docker:
    make test-stellantis-worker
    IMAGE=<tag> make test-stellantis-worker   # test an image built elsewhere
"""
import json
import os
import pathlib
import subprocess
import sys
import time

REPO = pathlib.Path(__file__).resolve().parents[1]
CONTEXT = REPO / "stack" / "stellantis-worker"
FIXTURE = REPO / "tests" / "stellantis_worker" / "fixture_server.py"
NAME = f"stellantis-worker-test-{os.getpid()}"
IMAGE = os.environ.get("IMAGE") or f"stellantis-worker-test:{os.getpid()}"
FIXTURE_PORT = 8000
EMAIL = "driver@example.com"
PASSWORD = "not-a-real-password"
CODE = "fixture-code-42"

failures = []


def check(label, ok, detail=""):
    print(f"  [{'ok  ' if ok else 'FAIL'}] {label}")
    if not ok:
        failures.append(f"{label}: {detail}")


def docker(*args, check_rc=True, timeout=None):
    proc = subprocess.run(["docker", *args], capture_output=True, text=True,
                          timeout=timeout)
    if check_rc and proc.returncode != 0:
        raise SystemExit(f"docker {' '.join(args[:2])} failed:\n"
                         f"{proc.stdout}{proc.stderr}")
    return proc


# Runs inside the container: one HTTP call to the worker, printed as JSON.
CALL = """
import json, sys, urllib.error, urllib.request
method, path, body = sys.argv[1], sys.argv[2], sys.argv[3]
req = urllib.request.Request("http://127.0.0.1:3000" + path, method=method,
    data=body.encode() if body else None,
    headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=120) as r:
        status, text = r.status, r.read().decode()
except urllib.error.HTTPError as e:
    status, text = e.code, e.read().decode()
print(json.dumps({"status": status, "body": text}))
"""


def call(method, path, payload=None):
    body = json.dumps(payload) if payload is not None else ""
    proc = docker("exec", NAME, "python", "-c", CALL, method, path, body,
                  check_rc=False, timeout=180)
    if proc.returncode != 0:
        return None, proc.stderr.strip()
    reply = json.loads(proc.stdout)
    return reply["status"], reply["body"]


def wait_for_health(deadline_s=120):
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        status, body = call("GET", "/health")
        if status == 200:
            return status, body
        time.sleep(2)
    return status, body


def main():
    if not os.environ.get("IMAGE"):
        print(f"--- docker build {CONTEXT.relative_to(REPO)}")
        build = subprocess.run(["docker", "build", "-t", IMAGE, str(CONTEXT)])
        if build.returncode != 0:
            print("FAIL: the worker image does not build")
            return 1

    print(f"--- {IMAGE} in {NAME} (--network none)")
    docker("create", "--name", NAME, "--network", "none", "--init", IMAGE)
    try:
        docker("cp", str(FIXTURE), f"{NAME}:/tmp/fixture_server.py")
        docker("start", NAME)
        docker("exec", "-d", NAME, "python", "/tmp/fixture_server.py",
               str(FIXTURE_PORT), EMAIL, PASSWORD, CODE)

        status, body = wait_for_health()
        check("/health answers 200", status == 200, f"{status} {body}")
        logs = docker("logs", NAME, check_rc=False)
        output = logs.stdout + logs.stderr
        check("the browser started at startup, not relaunched by /health",
              "Browser start" in output and "Restarting browser" not in output,
              output[-2000:])

        status, body = call("POST", "/", {})
        check("POST / without credentials answers 400",
              status == 400 and "Missing required params" in body,
              f"{status} {body}")

        status, body = call("POST", "/", {
            "url": f"http://127.0.0.1:{FIXTURE_PORT}/login",
            "email": EMAIL, "password": PASSWORD,
            "timeout_page": 20000, "timeout_input": 20000})
        check("POST / returns the code of the mymap:// redirect",
              status == 200 and json.loads(body) == {"code": CODE},
              f"{status} {body}")
    finally:
        if failures:
            logs = docker("logs", NAME, check_rc=False)
            print("--- worker logs\n" + logs.stdout + logs.stderr)
        docker("rm", "-f", NAME, check_rc=False)
        if not os.environ.get("IMAGE"):
            docker("rmi", IMAGE, check_rc=False)

    if failures:
        print("\n".join(["FAILED:"] + failures))
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
