import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI

import auth
import database


def setUpModule():
    database.DB_NAME = os.path.join(tempfile.gettempdir(), "test_auth_gate.db")


def tearDownModule():
    if os.path.exists(database.DB_NAME):
        os.remove(database.DB_NAME)


class TestAuthGate(unittest.TestCase):
    def _build_app(self) -> FastAPI:
        app = FastAPI()

        @app.get("/")
        def root():
            return {"ok": True}

        auth.configure_google_auth(app)
        return app

    def test_local_mode_skips_auth_middleware_and_adds_healthz(self):
        env = {"GOOGLE_CLIENT_ID": "", "K_SERVICE": ""}
        with patch.dict(os.environ, env, clear=False):
            app = self._build_app()
            self.assertEqual(len(app.user_middleware), 0)
            healthz_routes = [r for r in app.routes if getattr(r, "path", None) == "/healthz"]
            self.assertEqual(len(healthz_routes), 1)
            self.assertEqual(healthz_routes[0].endpoint(), {"status": "ok"})

    def test_cloud_run_fail_closed_when_client_id_missing(self):
        env = {"GOOGLE_CLIENT_ID": "", "K_SERVICE": "kpop-dat"}
        with patch.dict(os.environ, env, clear=False):
            with self.assertRaises(RuntimeError) as ctx:
                self._build_app()
            self.assertIn("GOOGLE_CLIENT_ID", str(ctx.exception))
            self.assertIn("K_SERVICE", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
