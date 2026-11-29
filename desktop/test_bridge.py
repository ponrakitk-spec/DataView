import threading
import time
import unittest
import uuid

from desktop.bridge import DesktopAPI
from dataview_analysis import Report
from worker.server import Jobs


class DesktopBridgeTests(unittest.TestCase):
    def setUp(self):
        def analyzer(platform, url, start, end, progress, check, **kwargs):
            check()
            progress("reading fixture")
            report = Report(start, end, limit=kwargs["limit"])
            report.add(url + "/video/1", "2026-11-26", 0)
            report.add(url + "/video/2", "2026-11-25", 42)
            report.complete = True
            return report
        self.jobs = Jobs(analyzer)
        self.api = DesktopAPI(self.jobs)

    def tearDown(self):
        self.api._stop()
        self.api._join(2)

    def data(self):
        return {"jobId": str(uuid.uuid4()), "platform": "TikTok", "url": "https://www.tiktok.com/@test", "mode": "latest", "amount": 2, "youtubeTabs": []}

    def test_ready_without_tunnel_or_access_key(self):
        response = self.api.request("GET", "/api/worker")
        self.assertEqual(response["status"], 200)
        self.assertEqual(response["body"]["status"], "online")

    def test_native_job_returns_the_same_result_contract_as_web(self):
        data = self.data()
        self.assertEqual(self.api.request("POST", "/api/analyze", data)["status"], 202)
        for _ in range(50):
            response = self.api.request("GET", "/api/analyze/" + data["jobId"])
            if response["body"]["status"] == "complete": break
            time.sleep(.02)
        result = response["body"]["result"]
        self.assertEqual(result["knownViews"], 2)
        self.assertEqual(result["averageViews"], 21)
        self.assertEqual(result["videos"][0]["views"], 0)

    def test_cancel_before_start_prevents_a_browser_launch(self):
        data = self.data()
        path = "/api/analyze/" + data["jobId"]
        self.assertEqual(self.api.request("DELETE", path)["body"]["status"], "cancelled")
        self.assertEqual(self.api.request("POST", "/api/analyze", data)["body"]["status"], "cancelled")

    def test_rejects_file_paths_unknown_methods_and_invalid_profiles(self):
        for method, path in [("GET", "/../.dataview/access.token"), ("GET", "file:///etc/passwd"), ("POST", "/shutdown"), ("GET", "/api/analyze/../worker")]:
            self.assertEqual(self.api.request(method, path)["status"], 404)
        data = self.data(); data["url"] = "http://127.0.0.1/private"
        self.assertEqual(self.api.request("POST", "/api/analyze", data)["status"], 400)
        self.assertEqual(self.api.request("POST", "/api/analyze", "x" * 5000)["status"], 400)

    def test_missing_job_is_reported(self):
        self.assertEqual(self.api.request("GET", "/api/analyze/" + str(uuid.uuid4()))["status"], 404)

    def test_window_close_stops_the_local_collector(self):
        self.api._stop(); self.api._join(2)
        self.assertTrue(self.jobs.stopping.is_set())
        self.assertFalse(self.jobs.thread.is_alive())


if __name__ == "__main__": unittest.main()
