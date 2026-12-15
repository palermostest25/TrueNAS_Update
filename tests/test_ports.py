import unittest

from app.jobs import normalize_app


class PortsTest(unittest.TestCase):
    def test_portal_and_used_ports(self):
        app = normalize_app({
            "name": "reelflow",
            "portals": {"Web UI": "http://0.0.0.0:8095/"},
            "active_workloads": {"used_ports": [
                {"container_port": 80, "protocol": "tcp", "host_ports": [
                    {"host_port": 8095, "host_ip": "0.0.0.0"}, {"host_port": 8095, "host_ip": "::"}]},
                {"container_port": 53, "protocol": "udp", "host_ports": [{"host_port": 53, "host_ip": "0.0.0.0"}]},
                {"container_port": 443, "protocol": "tcp", "host_ports": [{"host_port": 8443, "host_ip": "0.0.0.0"}]},
            ]},
        })
        self.assertEqual([(p["port"], p["web"], p["scheme"]) for p in app["ports"]],
                         [(8095, True, "http"), (8443, False, "https")])
        self.assertEqual(app["ports"][0]["label"], "Web UI")

    def test_no_ports(self):
        self.assertEqual(normalize_app({"name": "x"})["ports"], [])


if __name__ == "__main__":
    unittest.main()


class TagsTest(unittest.TestCase):
    def test_parse_image(self):
        from app.jobs import parse_image
        cases = {
            "ghcr.io/x/app:latest": (False, "latest"),
            "nginx": (False, "latest"),
            "linuxserver/plex:1.40.2": (True, "1.40.2"),
            "localhost:5000/app:2": (True, "2"),
            "localhost:5000/app": (False, "latest"),
            "redis:7.2@sha256:" + "a" * 64: (True, "7.2"),
            "app:nightly-amd64": (False, "nightly-amd64"),
        }
        for ref, (pinned, tag) in cases.items():
            info = parse_image(ref)
            self.assertEqual((info["pinned"], info["tag"]), (pinned, tag), ref)
        self.assertEqual(parse_image("docker.io/library/nginx:1")["repo"], "nginx")

    def test_retag_compose(self):
        from app.jobs import retag_compose
        compose = {"services": {"a": {"image": "x/app:1.0"}, "b": {"image": "redis:7"}, "c": {"image": "x/app:1.0"}}}
        self.assertEqual(retag_compose(compose, "x/app:1.0", "2.0"), "x/app:2.0")
        self.assertEqual([s["image"] for s in compose["services"].values()], ["x/app:2.0", "redis:7", "x/app:2.0"])
        self.assertIsNone(retag_compose(compose, "missing:1", "2"))
