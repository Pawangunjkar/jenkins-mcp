"""
Regression tests for Jenkins MCP request-encoding and state fixes.

Author: Pawan Gunjkar (pawangunjkar@gmail.com)

A fake Jenkins built on httpx.MockTransport records each request, so the tests
check exactly what would be sent to a real server.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs

import httpx

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

os.environ["JENKINS_MCP_CACHE_DIR"] = tempfile.mkdtemp()
for var in ("JENKINS_URL", "JENKINS_API_TOKEN"):
    os.environ.pop(var, None)

from jenkins_mcp import server  # noqa: E402
from jenkins_mcp.jenkins_client import _JenkinsSession  # noqa: E402


class FakeJenkins:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.routes: dict[tuple[str, str], httpx.Response] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = (request.method, request.url.raw_path.decode().split("?")[0])
        if key in self.routes:
            return self.routes[key]
        return httpx.Response(200, text="")

    def form(self, index: int = -1) -> dict[str, list[str]]:
        return parse_qs(self.requests[index].content.decode())


class JenkinsTestCase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeJenkins()
        client = httpx.Client(base_url="http://jenkins.test", transport=httpx.MockTransport(self.fake.handler))
        server._jenkins._sessions["default"] = _JenkinsSession(
            name="default", url="http://jenkins.test", username="admin", client=client
        )

    def tearDown(self):
        server._jenkins._sessions.clear()


class EncodingTests(JenkinsTestCase):
    def test_groovy_script_is_form_encoded(self):
        script = 'def a = 1 + 2 && true; println "100% done & ok"'
        server.jenkins_run_groovy_script(script, confirm=True)
        request = self.fake.requests[-1]
        self.assertEqual(request.url.path, "/scriptText")
        self.assertEqual(self.fake.form()["script"], [script])

    def test_replay_script_is_form_encoded(self):
        script = "pipeline { stages { stage('a&b') { steps { echo '1+1' } } } }"
        server.jenkins_replay_pipeline("folder/app", 7, script=script)
        form = self.fake.form()
        self.assertEqual(form["mainScript"], [script])
        self.assertIn("a&b", form["json"][0])

    def test_build_parameters_go_in_body_not_url(self):
        self.fake.routes[("POST", "/job/app/buildWithParameters")] = httpx.Response(
            201, headers={"Location": "http://jenkins.test/queue/item/42/"}
        )
        out = server.jenkins_build("app", parameters='{"TOKEN": "s3cr&t", "DEPLOY": true}')
        request = self.fake.requests[-1]
        self.assertEqual(request.url.query, b"")
        self.assertEqual(self.fake.form()["TOKEN"], ["s3cr&t"])
        self.assertEqual(self.fake.form()["DEPLOY"], ["true"])
        self.assertIn("Queue item: #42", out)
        self.assertNotIn("s3cr&t", out)

    def test_credential_xml_is_escaped_and_posted_directly(self):
        server.jenkins_create_credential(
            "db<prod>", "userpass", username="svc", password='p&ss<"word>', description="a & b"
        )
        request = self.fake.requests[-1]
        body = request.content.decode()
        self.assertTrue(body.startswith("<com.cloudbees.plugins.credentials.impl.UsernamePasswordCredentialsImpl>"))
        self.assertIn("<password>p&amp;ss&lt;\"word&gt;</password>", body)
        self.assertIn("<id>db&lt;prod&gt;</id>", body)
        self.assertNotIn("StoreImpl", body)

    def test_path_segments_are_url_encoded(self):
        server.jenkins_delete_view("My View/2", confirm=True)
        self.assertEqual(self.fake.requests[-1].url.raw_path, b"/view/My%20View%2F2/doDelete")
        server.jenkins_delete_credential("id#1", domain="_", store="system", confirm=True)
        self.assertEqual(
            self.fake.requests[-1].url.raw_path,
            b"/credentials/store/system/domain/_/credential/id%231/doDelete",
        )

    def test_folder_description_escaped(self):
        server.jenkins_create_folder("team", description="R&D <core>")
        self.assertIn("<description>R&amp;D &lt;core&gt;</description>", self.fake.requests[-1].content.decode())

    def test_plugin_name_validated(self):
        out = server.jenkins_install_plugin('git" /><evil', confirm=True)
        self.assertIn("Invalid plugin name", out)
        self.assertEqual(self.fake.requests, [])

    def test_copy_job_into_folder(self):
        server.jenkins_copy_job("team/api", "team/api-copy")
        request = self.fake.requests[-1]
        self.assertEqual(request.url.path, "/job/team/createItem")
        self.assertEqual(self.fake.form(), {"name": ["api-copy"], "from": ["/team/api"], "mode": ["copy"]})


class NodeStateTests(JenkinsTestCase):
    def test_enable_on_online_node_does_not_toggle(self):
        self.fake.routes[("GET", "/computer/agent-1/api/json")] = httpx.Response(
            200, json={"temporarilyOffline": False, "offline": False}
        )
        out = server.jenkins_enable_node("agent-1")
        self.assertIn("already online", out)
        self.assertFalse([r for r in self.fake.requests if r.method == "POST"])

    def test_disable_on_online_node_toggles_once_with_reason(self):
        self.fake.routes[("GET", "/computer/agent-1/api/json")] = httpx.Response(
            200, json={"temporarilyOffline": False}
        )
        server.jenkins_disable_node("agent-1", reason="patching & reboot")
        posts = [r for r in self.fake.requests if r.method == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].url.path, "/computer/agent-1/toggleOffline")
        self.assertEqual(parse_qs(posts[0].content.decode())["offlineMessage"], ["patching & reboot"])

    def test_disable_on_offline_node_does_not_toggle(self):
        self.fake.routes[("GET", "/computer/(built-in)/api/json")] = httpx.Response(
            200, json={"temporarilyOffline": True}
        )
        out = server.jenkins_disable_node("master")
        self.assertIn("already offline", out)
        self.assertFalse([r for r in self.fake.requests if r.method == "POST"])


class BuildLogTests(JenkinsTestCase):
    def test_large_log_keeps_tail(self):
        log = "start\n" + ("x" * 100_000) + "\nBUILD FAILED: compilation error"
        self.fake.routes[("GET", "/job/app/5/consoleText")] = httpx.Response(200, text=log)
        out = server.jenkins_get_build_log("app", 5)
        self.assertIn("BUILD FAILED: compilation error", out)
        self.assertNotIn("start\n", out)
        self.assertIn("showing the last", out)

    def test_progressive_offset_is_used(self):
        self.fake.routes[("GET", "/job/app/lastBuild/logText/progressiveText")] = httpx.Response(
            200, text="new lines", headers={"X-Text-Size": "2048", "X-More-Data": "true"}
        )
        out = server.jenkins_get_build_log("app", 0, start_line=1024)
        self.assertEqual(self.fake.requests[-1].url.params.get("start"), "1024")
        self.assertIn("Next offset: 2048", out)
        self.assertIn("still running", out)


if __name__ == "__main__":
    unittest.main()
